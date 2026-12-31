"""IPAD and SSF planner, current protection, archive and segment semantics."""

import pytest

from tests.desktop import test_passive_program as peer
from tools.verify.acquisition.we1_editor import design
from voltlab.acquisition import passive_program, trailer
from voltlab.experiments.bench_program import configuration
from voltlab.experiments.native_program import describe
from voltlab.workflow import sessions
from voltlab.workflow.passive_record import verify

api = peer.api
IPAD = dict(
    ei="0.010",
    peak="-0.015",
    ret="0",
    stay="0.004",
    ox="0.015",
    red="-0.015",
    t1="0.055",
    forward="0.178",
    backward="0.171",
    stayT="0.069",
    oxT="0.055",
    redT="0.100",
    repeat="83",
)
SSF = dict(ei="0.005", sequence="-0.015:0.015:25:-0.01:0.085", si="3", dt="0.017")


@pytest.mark.parametrize(("m", "fields", "count", "slot"), [("ipad", IPAD, 83, 85), ("ssf", SSF, 15, 81)])
def test_phase_round_trip(api, monkeypatch, m, fields, count, slot):
    row = design("pulse-" + m)
    row["fields"].update(fields)
    info = describe(row)
    assert info["primarySlots"] == [slot] and info["points"] == count
    session, _ = peer.run(api, monkeypatch, m, fields=fields)
    assert not session.error, session.error
    items, settings, state = sessions.load(session.path)
    assert state == "complete"
    verify(items, settings, state)
    name, (_, x, y, _) = items[0]
    assert len(y) == count
    if m == "ssf":
        assert list(name.source["原码个数"]) == [3] * 10 + [1] * 5
        assert x[-1] == pytest.approx(1.285)
        name.metadata["扫描增量 / mV"] = 1
    else:
        assert x[-1] == pytest.approx(0.628 * 83)
        assert name.metadata["积分窗 / ms"] == 369
        name.metadata["积分窗 / ms"] = 628
    with pytest.raises(ValueError, match="原始计划"):
        verify(items, settings, state)


@pytest.mark.parametrize(("method", "fields"), [("ipad", IPAD), ("ssf", SSF)])
@pytest.mark.parametrize("fault", ["stop", "short", "guard"])
def test_early_stop(api, monkeypatch, method, fields, fault):
    session, _ = peer.run(api, monkeypatch, method, fault, fields=fields)
    items, settings, state = sessions.load(session.path)
    assert state != "complete" and len(items[0][1][1]) == 4
    if fault == "stop":
        assert state == "stopped"
        verify(items, settings, state)
        if method == "ssf":
            stop = items[0][0].metadata["停止通信"]
            assert stop["ssf_frame_bytes"] == 12
            stop["ssf_frame_bytes"] = 16
            with pytest.raises(ValueError, match="原码宽度"):
                verify(items, settings, state)
    else:
        assert session.error


@pytest.mark.parametrize(("m", "changes"), [("ipad", dict(peak="0.35")), ("ssf", dict(ei="-0.1"))])
def test_dry_only(m, changes):
    row = design("pulse-" + m)
    assert not {"start_mv", "phase_mv"} & configuration(m, row["fields"]).keys()
    row["fields"].update(changes)
    assert describe(row)["encoding"] == "primary"
    with pytest.raises(ValueError, match="夹具"):
        passive_program.resolve(configuration(m, row["fields"]))


def test_ipad_11_mv_encodes_the_actual_level():
    fields = design("pulse-ipad")["fields"] | dict(peak="0.011")
    p = passive_program.resolve(configuration("ipad", fields))
    assert p.levels[1] == 11 and int.from_bytes(p.request[174:176], "little") == 32878


def test_original_may_skip_three_intervals():
    with pytest.raises(ValueError, match="原厂精度"):
        passive_program.resolve(configuration("ssf", SSF | dict(sequence="-0.015:0.015:25:-0.01:0.051")))


def test_ssf_partial_is_not_a_complete_frame():
    stop = dict(
        format=1,
        trailing_bytes=0,
        excess_bytes=0,
        ssf_frame_bytes=120,
        partial_bytes=119,
        partial_hex="aa" * 119,
    )
    assert len(trailer.inspect(stop).interrupted) == 119
    with pytest.raises(ValueError):
        trailer.inspect(stop | dict(partial_bytes=120, partial_hex="aa" * 120))
