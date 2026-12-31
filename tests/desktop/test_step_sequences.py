"""Variable step schedules at the same desktop boundary as the field runs."""

import numpy as np
import pytest

from tests.desktop import test_passive_program as peer
from tools.verify.acquisition.we1_editor import design
from voltlab.acquisition import dummy, passive_program
from voltlab.data.bench import statistics
from voltlab.experiments.bench_program import configuration
from voltlab.experiments.native_program import compile_requests
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.workflow import sessions
from voltlab.workflow.passive_record import verify

api = peer.api

CA = dict(ei=".004", eh=".015", el="-.012", pn="n", pulse=".119", fast=".007", count="5")
CC = dict(ei="-.006", ef=".012", pulse="2.761", fast=".251", count="4")


@pytest.mark.parametrize(
    "key,fields,pair,n,mode",
    [
        ("ca", CA, (-12, 15), 17, 4),
        ("cc", CC, (12, -6), 11, 5),
        ("ca", dict(CA, pulse="1.32", fast=".132", count="3"), (-12, 15), 10, 5),
        ("cc", dict(CC, pulse=".96", fast=".008", count="2"), (12, -6), 120, 4),
    ],
)
def test_chrono(api, monkeypatch, key, fields, pair, n, mode):
    session, wire = peer.run(api, monkeypatch, key, fields=fields)
    assert not session.error and wire.stops == 0, session.error
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    verify(items, settings, state)
    [(title, (_, x, y, _))] = items
    m = title.metadata
    levels = [pair[i % 2] for i in range(int(fields["count"]))]
    assert m["每段点数"] == n and m["阶跃序列 / mV"] == levels and len(y) == n * len(levels)
    assert session.spec.size == mode and session.check.settings() == configuration(key, fields)
    assert np.array_equal(title.source["名义阶跃电位 / V"], np.repeat(levels, n) / 1000)
    current = y if key == "ca" else title.source["电流 / A"]
    stats = statistics(items)
    assert stats["phase"] == len(levels) and stats["segmentMean"] == pytest.approx(
        np.mean(current[-n:]) * 1e6
    )
    assert x[-1] == pytest.approx(float(fields["pulse"]) * len(levels))
    m["每段点数"] += 1
    with pytest.raises(ValueError, match="阶跃"):
        verify(items, settings, state)


@pytest.mark.parametrize("fault", ["guard", "stop", "short", "extra"])
def test_chrono_abort(api, monkeypatch, fault):
    session, wire = peer.run(api, monkeypatch, "cc", fault, fields=CC)
    items, _, state = sessions.load(session.path)
    assert state != "complete" and (session.error or state == "stopped")
    if fault != "extra":
        assert len(items[0][1][1]) == 4 and wire.stops == 2
    if fault == "stop":
        assert state == "stopped" and session.trace["stop"]["partial_hex"] == "71"


def test_chrono_limits():
    row = design("pulse-ca")
    row["fields"].update(CA, el="-.418", eh=".581", count="20", pulse="25", fast=".005")
    result = compile_requests(compile_operating_plan(row))
    assert result["primarySlots"] == [16] and result["points"] == 100000 and not result["dispatchable"]
    cfg = configuration("ca", row["fields"])
    with pytest.raises(ValueError, match="夹具"):
        passive_program.resolve(cfg)
    for bad in (
        dict(segments=2),
        dict(hold_ms=28),
        dict(hold_ms=120),
        dict(start_mv=33),
        dict(sample_ms=True),
    ):
        with pytest.raises(ValueError):
            dummy.chrono.compile_plan(dict(configuration("ca", CA), **bad))
    with pytest.raises(ValueError, match="10 mV"):
        dummy.chrono.compile_plan(configuration("cc", dict(CC, ef="0.004")))


STEP = dict(ei=".006", steps="0.009:0.021,-0.005:0.035,0:0.014", dt=".007", cycles="11")


@pytest.mark.parametrize("fault", ["", "stop", "guard", "short", "extra"])
def test_step_variable_and_reopen(api, monkeypatch, fault):
    session, wire = peer.run(api, monkeypatch, "step", fault, fields=STEP)
    items, settings, state = sessions.load(session.path)
    [(title, (_, x, y, _))] = items
    if fault:
        assert state != "complete" and (session.error or state == "stopped")
        if fault != "extra":
            assert len(y) == 4 and wire.stops == 2
        if fault == "stop":
            assert state == "stopped" and session.trace["stop"]["partial_hex"] == "71"
            verify(items, settings, state)
        return
    assert state == "complete" and not session.error and wire.stops == 0
    verify(items, settings, state)
    p = session.check
    assert p.mv == 6 and p.count == 110 and p.samples == (3, 5, 2) and x[-1] == pytest.approx(0.77)
    assert p.settings() == configuration("step", dict(STEP, electrode="on"))
    s = statistics(items)
    assert (s["phase"], s["cycle"], s["segmentCount"]) == (3, 11, 2)
    assert s["segmentMean"] == pytest.approx(np.mean(y[-2:]) * 1e6)
    assert list(title.source["阶跃号"][:11]) == [1, 1, 1, 2, 2, 2, 2, 2, 3, 3, 1]
    title.source["循环号"] = np.zeros_like(x)
    with pytest.raises(ValueError, match="阶跃"):
        verify(items, settings, state)


def test_step_independent_limits():
    row = design("pulse-step")
    row["fields"].update(STEP, steps=".321:.021,-.325:.049", cycles="10000")
    result = compile_requests(compile_operating_plan(row))
    assert result["primarySlots"] == [82] and result["points"] == 100000 and not result["dispatchable"]
    with pytest.raises(ValueError, match="夹具"):
        passive_program.resolve(configuration("step", row["fields"]))
    cfg = configuration("step", dict(STEP, electrode="on"))
    with pytest.raises(ValueError, match="内阻"):
        dummy.resolve(cfg)
    p = dummy.resolve(dict(cfg, start_mv=0))
    assert dummy.resistor.supported(p) and p.settings() == dict(cfg, start_mv=0)
    for bad in (
        dict(start_mv=True),
        dict(durations_ms=[21, 35, 8]),
        dict(sample_ms=0),
        dict(cycles=10001),
    ):
        with pytest.raises(ValueError):
            passive_program.resolve(dict(cfg, **bad))
    p = passive_program.resolve(dict(cfg, durations_ms=[130, 260, 390], sample_ms=130))
    assert p.timing.low == 64799 and p.samples == (1, 2, 3)
