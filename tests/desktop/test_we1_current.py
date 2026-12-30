"""Only the USB peer is synthetic. Exercise review through the persisted record."""

from copy import deepcopy

import numpy as np
import pytest

from tests.desktop import test_we1_plan as lab
from tests.desktop.test_planned_capture_extended import plan
from voltlab.acquisition import we1_record
from voltlab.experiments import we1_plan
from voltlab.workflow import sessions

api, call = lab.api, lab.call


def design(method, **fields):
    d = lab.design("cp") if method == "cp" else plan(method)
    d["fields"].update(fields)
    return d


CASES = [
    (design("cpcr", current="-.2", final=".3", rate=".1", el="-.5", eh=".5", dt=".01"), 500),
    (design("istep", currents=".3:.4,-.2:.6,0:.2", cycles="3", el="-.5", eh=".5", dt=".01"), 360),
    (
        design(
            "cp",
            current="-.3",
            anodic=".2",
            cathTime=".6",
            anTime=".4",
            segments="8",
            dt=".01",
            el="-.5",
            eh=".5",
        ),
        400,
    ),
    (design("cpcr", current=".5", final="-.5", rate=".25", el="-.8", eh=".8", dt=".02"), 200),
    (
        design(
            "istep",
            currents="-.2:.5,.03:.5",
            cycles="2",
            controlRange="separate",
            el="-.6",
            eh=".7",
            dt=".05",
        ),
        40,
    ),
    (
        design(
            "cp",
            current="-.5",
            anodic=".03",
            controlRange="separate",
            cathTime=".4",
            anTime=".6",
            segments="5",
            dt=".02",
            el="-.9",
            eh=".9",
        ),
        120,
    ),
    (design("cpcr", final=".02"), 200),
    (design("istep", cycles="2"), 150),
    (
        design(
            "cp",
            current="-.004",
            anodic=".021",
            dt=".1",
            segments="5",
            cathTime="1.5",
            anTime="1.5",
            el="-.04",
        ),
        75,
    ),
    (design("cp", current="-.0101", controlRange="separate"), 50),
]


def start(api, d):
    scope = "external-we1-only" if d["tech"] == "cp" else "we1-dummy-only"
    q = call(api, "instrumentPlanReview", dict(row=d, scope=scope))
    return call(
        api,
        "instrumentPlanStart",
        dict(token=q["token"], port="COM3", scope=scope, confirmed=True, paper={}),
    )


@pytest.mark.parametrize("row,n", CASES)
def test_current_plan(api, monkeypatch, tmp_path, row, n):
    wire, _, p = lab.substitute(monkeypatch, row)
    assert p.timing.count == n
    result = start(api, row)
    api._session.thread.join(8)
    status = call(api, "poll")
    assert status["state"] == "complete", status.get("error")
    assert not wire.steps and api._session.trace["closed"]
    [(name, (_, x, y, _))], settings, state = sessions.load(tmp_path / result["record"])
    assert state == "complete" and len(x) == len(y) == n
    assert settings["plannedDeviceCheck"]["row"] == row
    trace = name.metadata["WE1 原始记录"]
    assert len(we1_record.verify(trace).samples) == n
    current = name.source["设定电流 / mA"]
    assert len(current) == n
    if p.method == "CPCR":
        assert name.metadata["斜坡起点 / mA"] == p.start_ma
        assert current[-1] == pytest.approx(p.end_ma)
    elif p.method == "ISTEP":
        np.testing.assert_allclose(current, [s.ma for _, s in p.schedule()])
    else:
        assert current[0] == pytest.approx(float(row["fields"]["current"]))
    bad = deepcopy(trace)
    bad["configuration"]["profile"]["sample_us"] *= 2
    with pytest.raises(ValueError):
        we1_record.verify(bad)


@pytest.mark.parametrize("row,n", CASES[:2])
def test_stopped_prefix(api, monkeypatch, tmp_path, row, n):
    wire, _, _ = lab.substitute(monkeypatch, row, "stop")
    r = start(api, row)
    assert wire.gate.wait(4)
    result = call(api, "end", dict(record=r["record"]))
    assert result["state"] == "stopped", result.get("error")
    [(name, (_, x, _, _))], _, state = sessions.load(tmp_path / r["record"])
    assert state == "stopped" and len(x) == 4 < n
    assert len(we1_record.verify_stopped(name.metadata["WE1 原始记录"]).samples) == 4


@pytest.mark.parametrize(
    "d",
    [
        design("cpcr", current="-1.1", final="1", el="-1.25", eh="1.25"),
        design("istep", currents=".25:.5,-.1:.5"),
        design("cpcr", current="0.0030001"),
        design("istep", currents=".02:.251,.03:.5"),
        design("cp", current="-.8", el="-.6", eh="1.2"),
    ],
)
def test_reject_unsafe_or_lossy(d):
    with pytest.raises(ValueError):
        we1_plan.resolve(d)


@pytest.mark.parametrize("row,n", CASES[:3])
def test_guard_respects_actual_plan_limits(api, monkeypatch, row, n):
    wire, _, p = lab.substitute(monkeypatch, row)
    spec = p.channel(dict(lab.COEFF, span=getattr(p, "span", 10)))
    for index, (packet, payload) in enumerate(wire.steps):
        if packet[2:] == wire.launch:
            tag = payload[:1] if p.method == "CP" else b""
            wire.steps[index] = (
                packet,
                tag + lab.word(spec, 0.3)[len(tag) :] + tag + lab.word(spec, -0.6)[len(tag) :],
            )
            break
    start(api, row)
    api._session.thread.join(6)
    status = call(api, "poll")
    assert status["state"] == "error" and "保护窗口" in status["error"]
    trace = api._session.trace
    assert trace["closed"] and trace["exit_sequence"] == "sent"
    accepted, rejected = trace["series"]["readings"]
    assert accepted["value"] == pytest.approx(0.3, abs=1e-5)
    assert "value" not in rejected and rejected["raw_hex"]


def test_timed_hold_stream(api, monkeypatch, tmp_path):
    from tests.desktop.test_planned_capture_we1_bridge import review, start
    from tools.verify.acquisition.we1_editor import design as example

    d = example("hold")
    wire, _, program = lab.substitute(monkeypatch, d)
    offer = review(api, d)
    assert offer["nativeCP"]["holdPoints"] == 25
    reply = start(api, offer)
    api._session.thread.join(6)
    status = call(api, "poll")
    assert status["state"] == "complete", (status.get("error"), api._session.message)
    assert not wire.steps
    [(v, (k, x, y, _)), (i, (k2, t, current, _))], _, state = sessions.load(tmp_path / reply["record"])
    assert (k, k2, len(x), len(t), state) == ("V", "t", 70, 25, "complete")
    assert set(v.source["状态字节"]) == {0, 1}
    assert i.source["状态字节"].tolist() == [3] * 10 + [2] * 15
    assert i.source["保持设定电位 / V vs. Ref."] == pytest.approx([-0.05] * 10 + [0.05] * 15)
    assert np.array_equal(np.sort(np.r_[v.source["接收序号"], i.source["接收序号"]]), np.arange(1, 96))
    trace = v.metadata["WE1 原始记录"]
    assert len(we1_record.verify(trace).samples) == 95
    assert bytes.fromhex(trace["series"]["request_hex"])[30:36] == bytes([15, 0, 10, 0, 2, 0])
    bad = deepcopy(trace)
    bad["series"]["cp_hold_fields"]["high"] = 14
    with pytest.raises(ValueError):
        we1_record.verify(bad)
    assert call(api, "restore", reply["record"])[2] == "complete"


def test_stop_during_anodic_hold(api, monkeypatch, tmp_path):
    from tests.desktop.test_planned_capture_we1_bridge import review, start
    from tools.verify.acquisition.we1_editor import design as example

    d = example("hold-reverse")
    wire, _, _ = lab.substitute(monkeypatch, d, "stop")
    reply = start(api, review(api, d))
    assert wire.gate.wait(5)
    state = call(api, "end", dict(record=reply["record"]))
    assert state["state"] == "stopped", state.get("error")
    items, _, state = sessions.load(tmp_path / reply["record"])
    assert state == "stopped"
    [(v, (_, x, _, _)), (i, (_, t, _, _))] = items
    assert (len(x), len(t)) == (30, 25)
    assert i.source["状态字节"].tolist() == [2] * 25
    assert len(we1_record.verify_stopped(v.metadata["WE1 原始记录"]).samples) == 55
