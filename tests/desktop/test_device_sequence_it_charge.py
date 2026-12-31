"""Production queue with variable i-t charge/time endpoint and injected Link bytes."""

import json
import sqlite3

import pytest

from tests.desktop import test_impt_timed
from tests.desktop.test_device_sequence import E, I, finished, gate, next_, ok, review
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_it_charge_endpoint import design, wirepoints
from tests.desktop.test_planned_capture import plan as internal_plan
from voltlab.acquisition.we1_record import verify
from voltlab.desktop.controllers import capture
from voltlab.workflow import sessions, worklist


def authorization(g):
    first = next(s for s in g["steps"] if s["state"] == "pending")
    return dict(
        key=g["key"],
        port=g["port"],
        firstScope=first["scope"],
        confirmed=True,
        recoveryConfirmed=bool(g["parent"]),
    )


def confirmed(api, g):
    args = authorization(g)
    assert not api.call("deviceQueueConfirm", args)["ok"]
    assert not api.call("deviceQueueConfirm", dict(args, acceptChargeEndpoint=False))["ok"]
    return ok(api, "deviceQueueConfirm", dict(args, acceptChargeEndpoint=True))


def test_queue_signed_charge_or_time_and_fixed_trace(api, monkeypatch, tmp_path):
    threshold = design(voltage="-.006", charge=".00000015", rhe=True)
    maximum = design(voltage=".006", dt=".125", duration=".875", charge=".00001")
    fixed = design(voltage=".006", dt=".125", duration=".875")
    g = review(api, [(E, threshold), (E, maximum), (E, fixed), (I, internal_plan("it"))])
    assert g["steps"][0]["plan"]["program"]["points"] is None
    assert g["steps"][1]["plan"]["maximumSamples"] == 7
    assert g["steps"][2]["plan"]["program"]["points"] == 7
    p = confirmed(api, g)
    for j, (row, vals, reasons) in enumerate(
        [
            (threshold, [-1e-6, 1e-6, -1e-6, -1e-6], ["charge"]),
            (maximum, [1e-6] * 7, ["time"]),
            (fixed, [1e-6] * 7, ["time"]),
        ]
    ):
        wire, _ = wirepoints(monkeypatch, row, vals)
        r = next_(api, p)
        status, out = finished(api, p, r)
        assert status["state"] == "complete" and out["state"] == "running", (status, out)
        assert out["done"] == j + 1 and not wire.steps and wire.stops == 2
        [(name, data)], settings, state = sessions.load(tmp_path / r["record"])
        assert state == "complete" and len(data[1]) == len(vals) and settings["basis"] == "original"
        assert settings["deviceSequence"]["plan"] == g["steps"][j]["plan"]
        endpoint = name.metadata["截止证据"]
        assert endpoint["index"] == len(vals) and endpoint["reasons"] == reasons
        verified = verify(name.metadata["WE1 原始记录"])
        assert verified.trace["series"]["endpoint"] == endpoint
        assert verified.plan.mv == (-6 if j == 0 else 6) and verified.plan.range_code == 4
        assert name.source["接收累积电量 / C"][-1] == endpoint["charge_C"]
        if j == 0:
            assert endpoint["charge_C"] < -1.5e-7 and data[2][0] < 0 < data[2][1]
        summary = sessions.describe(tmp_path / r["record"])
        assert summary["expected"] == (None if j < 2 else len(vals))
        assert summary["integrity"]["plan"] == ("variable" if j < 2 else "matched")
        history = worklist.details(worklist.load(g["key"]))["steps"][j]
        assert bool(history.get("chargeEndpoint")) == (j < 2)
        if j < 2:
            assert history["maximumSamples"] >= len(vals) and history["recordedPoints"] == len(vals)
    hold = next_(api, p)
    assert hold["changedFixture"] and hold["scope"] == I
    assert len(list(tmp_path.glob("*.vlt"))) == 3
    r = gate(api, p, hold)
    status, out = finished(api, p, r)
    assert status["state"] == "complete" and out["state"] == "complete" and out["done"] == 4
    assert len(list(tmp_path.glob("*.vlt"))) == 4


@pytest.mark.parametrize("fault", ["first", "extra", "operator", "short", "exit", "guard"])
def test_charge_stop_faults_preserve_raw_without_advancing(api, monkeypatch, tmp_path, fault):
    row = design(
        voltage=".006",
        charge=".000000001"
        if fault == "first"
        else ".00000015"
        if fault in ("extra", "exit")
        else ".00001",
    )
    vals = [1e-6] if fault == "first" else [1e-6] * 2 if fault in ("extra", "exit") else [1e-6] * 3
    if fault == "guard":
        vals = [1e-6, 150e-6]
    wire, _ = wirepoints(
        monkeypatch,
        row,
        vals,
        fault={"operator": "stop", "short": "short", "exit": "exit"}.get(fault, ""),
        extra=fault == "extra",
    )
    g = review(api, [(E, row), (E, design())])
    p = confirmed(api, g)
    r = next_(api, p)
    if fault == "operator":
        assert wire.gate.wait(4)
        ok(api, "end", dict(record=r["record"]))
    status, out = finished(api, p, r)
    assert status["state"] == ("stopped" if fault == "operator" else "error"), (status, out)
    assert out["state"] == "stopped" and out["done"] == 0
    assert not api.call("deviceQueueAdvance", p)["ok"]
    [(name, data)], _, state = sessions.load(tmp_path / r["record"], single_input=True)
    assert state == ("stopped" if fault == "operator" else "incomplete")
    assert len(data[1]) == (1 if fault == "guard" else len(vals)) and name.metadata["WE1 原始记录"]
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    assert len(list(tmp_path.glob("*.vlt"))) == 1


def test_charge_endpoint_tamper_stops(api, monkeypatch, tmp_path):
    row = design(charge=".00000015")
    g = review(api, [(E, row), (E, design())])
    p = confirmed(api, g)
    wirepoints(monkeypatch, row, [1e-6] * 2)
    r = next_(api, p)
    api._session.thread.join(8)
    assert ok(api, "poll")["state"] == "complete"
    with sqlite3.connect(tmp_path / r["record"]) as db:
        meta = json.loads(db.execute("select meta from run").fetchone()[0])
        meta[0][6]["截止证据"]["reasons"] = ["time"]
        db.execute("update run set meta=?", (json.dumps(meta, ensure_ascii=False),))
    out = ok(api, "deviceQueueFinish", dict(p, record=r["record"]))
    assert out["state"] == "stopped" and out["done"] == 0 and out["error"]


def test_two_variable_endpoint_approvals_are_independent(api, monkeypatch, tmp_path):
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("review must not access serial"))
    row = design(charge=".00001")
    g = review(api, [(E, row), (E, test_impt_timed.design())])
    args = authorization(g)
    for p in (args, dict(args, acceptChargeEndpoint=True), dict(args, acceptTimedEndpoint=True)):
        assert not api.call("deviceQueueConfirm", p)["ok"]
    p = ok(api, "deviceQueueConfirm", dict(args, acceptChargeEndpoint=True, acceptTimedEndpoint=True))
    out = ok(api, "deviceQueueStop", dict(p, record=None))
    assert out["state"] == "stopped" and not list(tmp_path.glob("*.vlt"))
    # The editor and endpoint now support 300.1 s and 1 mC. Review both
    # without granting execution, and test the actual upper bounds.
    allowed = review(api, [(E, design(charge=".001")), (E, design(duration="300.1", charge=".00001"))])
    assert [s["plan"]["maximumSamples"] for s in allowed["steps"]] == [10, 3001]
    assert allowed["steps"][0]["plan"]["chargeLimitC"] == 0.001
    assert not api.call("deviceQueueConfirm", authorization(allowed))["ok"]
    for scope, d in [
        (I, row),
        (E, design(charge="100001")),
        (E, design(duration="6553.7", charge=".00001")),
    ]:
        assert not api.call(
            "deviceQueueReview", dict(port="COM3", title="bad", steps=[dict(row=d, scope=scope)])
        )["ok"]


def test_both_endpoints_at_last_sample_are_normal(api, monkeypatch, tmp_path):
    row = design(dt=".1", duration=".2", charge=".00000005")
    g = review(api, [(E, row), (E, design())])
    p = confirmed(api, g)
    wire, _ = wirepoints(monkeypatch, row, [0, 1e-6])
    r = next_(api, p)
    status, out = finished(api, p, r)
    assert status["state"] == "complete" and out["state"] == "running" and out["done"] == 1
    [(name, data)], _, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and len(data[1]) == 2 and not wire.steps
    assert name.metadata["截止证据"]["reasons"] == ["charge", "time"]
    out = ok(api, "deviceQueueStop", dict(p, record=None))
    assert out["state"] == "stopped"
