"""Variable alternating wave settings through desktop planning, capture and recovery."""

import pytest

from tests.desktop import test_passive_program as peer
from tools.verify.acquisition.we1_editor import design
from voltlab.acquisition import passive_program
from voltlab.acquisition.checks import alternating as ac
from voltlab.acquisition.decoders.adc import single
from voltlab.experiments.bench_program import configuration
from voltlab.experiments.native_program import compile_requests
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.workflow import sessions
from voltlab.workflow.passive_record import verify

api = peer.api
UP = dict(ei="-.006", ef=".011", si="1", amp="5", freq="80", period=".4")
DOWN = dict(ei=".015", ef="-.015", si="3", amp="6", freq="50", period=".3")


@pytest.mark.parametrize(
    "key,fields,count,ident,avg",
    [
        ("acv", UP, 17, 550, 27),
        ("shacv", DOWN, 10, 940, 12),
        ("acv", dict(DOWN, amp="3", ef="-.013", period=".333"), 9, 470, 14),
    ],
)
def test_plan(api, monkeypatch, key, fields, count, ident, avg):
    session, wire = peer.run(api, monkeypatch, key, fields=fields)
    assert not session.error and wire.stops == 2, session.error
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    verify(items, settings, state)
    assert session.trace["series"]["acknowledged"] == count
    p = session.check
    assert p.count == count and p.timing.low == avg and ac.identifier(p) == ident
    assert [name.metadata["通道"] for name, _ in items] == ["幅值", "同相", "正交"]
    for name, (_, x, y, _) in items:
        assert len(x) == len(y) == count and list(x) == list(ac.coordinates(p))
        assert name.metadata["参与平均的交流周期数"] == avg
        assert name.metadata["正弦幅度 / mV"] == int(fields["amp"])
        assert name.metadata["计划末点 / V"] == x[-1]
    items[1][0].metadata["正弦幅度 / mV"] += 1
    with pytest.raises(ValueError, match="交流扫描"):
        verify(items, settings, state)


@pytest.mark.parametrize("fault", ["stop", "guard", "short", "extra"])
def test_stop(api, monkeypatch, fault):
    s, w = peer.run(api, monkeypatch, "shacv", fault, fields=DOWN)
    items, settings, state = sessions.load(s.path)
    assert state != "complete" and (s.error or state == "stopped")
    assert w.stops == 2 and len(items) == 3
    if fault != "extra":
        assert s.count == 4 and all(len(data[1]) == 4 for _, data in items)
    if fault == "stop":
        assert s.trace["stop"]["partial_hex"] == "71" and state == "stopped"
        verify(items, settings, state)


def test_calibration_and_limits():
    row = design("pulse-acv")
    row["fields"].update(UP, ei="-.25", ef=".18", si="5")
    audit = compile_operating_plan(row)
    preview = compile_requests(audit)
    assert preview["encoding"] == "calibration" and preview["points"] == 86
    a, b = [compile_requests(audit, coeff={"ratio": single(r)}) for r in (0.995, 1.003)]
    assert a["primarySlots"] == [24] and a["bodySha256"] != b["bodySha256"] and not a["dispatchable"]
    assert a["waveformSha256"] == b["waveformSha256"] == preview["waveformSha256"]
    cfg = configuration("acv", row["fields"])
    with pytest.raises(ValueError, match="夹具"):
        passive_program.resolve(cfg)
    for bad in (
        dict(frequency=10),
        dict(frequency=101),
        dict(period_ms=100),
        dict(amplitude_mv=9),
        dict(step_mv=0),
        dict(table=[]),
        dict(period_ms=True),
    ):
        with pytest.raises(ValueError):
            ac.compile_plan(dict(cfg, **bad))
