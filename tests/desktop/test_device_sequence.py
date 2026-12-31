"""Real product queue entrance; only raw USB transport or internal ADC input is synthetic."""

from copy import deepcopy

import pytest

from tests.desktop import test_we1_plan
from tests.desktop.test_planned_capture import plan as internal_plan
from voltlab.acquisition import dummy
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture, device_sequence
from voltlab.workflow import sessions, worklist

I, E = "internal-resistor-only", "external-we1-only"


def ok(a, c, p=None):
    r = a.call(c, p)
    assert r["ok"], (c, r)
    return r["value"]


@pytest.fixture
def api(monkeypatch, tmp_path):
    import serial

    def no(*a, **k):
        pytest.fail("real transport or remote endpoint")

    monkeypatch.setattr(serial, "Serial", no)
    monkeypatch.setattr(capture.station, "configured", no)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda p: False)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)

    def local(port, *, confirmed, internal, points, interval, trace, ready, received, cancel):
        assert port == "COM3" and confirmed
        spec = dummy.resolve(internal, interval, points).channel(dict(zero=0.0, gain=1.0))
        trace.update(
            firmware={"version": "synthetic"}, connection_check={"passed": True, "potential_V": 0.0}
        )
        ready(spec)
        for j in range(points):
            if cancel():
                break
            received(((32768 + j) * spec.divider).to_bytes(spec.size, "little"), (j + 1) * interval)
        trace.update(
            closed=True, exit_sequence="sent", series={"state": "cancelled" if cancel() else "complete"}
        )

    monkeypatch.setattr(dummy, "acquire", local)
    a = Api()
    yield a
    a._shutdown()


def review(a, rows):
    return ok(
        a,
        "deviceQueueReview",
        {
            "port": "COM3",
            "title": "fixture only",
            "steps": [dict(row=row, scope=scope) for scope, row in rows],
        },
    )


def confirmed(a, g):
    first = next(x for x in g["steps"] if x["state"] == "pending")
    return ok(
        a,
        "deviceQueueConfirm",
        dict(
            key=g["key"],
            port=g["port"],
            firstScope=first["scope"],
            confirmed=True,
            recoveryConfirmed=bool(g["parent"]),
        ),
    )


def next_(a, p, **extra):
    return ok(a, "deviceQueueAdvance", dict(p, **extra))


def finished(a, p, r, *, stop=False, timeout=7):
    a._session.thread.join(timeout)
    assert not a._session.thread.is_alive()
    v = ok(a, "poll", {})
    ans = ok(a, "deviceQueueStop" if stop else "deviceQueueFinish", dict(p, record=r["record"]))
    if ans["state"] == "running":
        p.update(index=ans["index"], permit=ans["permit"])
    return v, ans


def gate(a, p, r):
    return next_(
        a,
        p,
        waitAck={"index": r["index"], "token": r["waiting"]["token"]},
        confirmed=True,
        port=r["port"],
        scope=r["scope"],
    )


def test_consecutive_records_and_wiring_boundary(api, monkeypatch, tmp_path):
    rows = [
        (I, internal_plan("it")),
        (I, internal_plan("lsv")),
        (E, test_we1_plan.design("cv")),
        (E, test_we1_plan.design("cp", True)),
    ]
    originals = deepcopy(rows)
    g = review(api, rows)
    assert len(g["steps"]) == 4 and not list(tmp_path.glob("*.vlt"))
    rows[0][1]["fields"]["ei"] = "-0.004"
    p = confirmed(api, g)
    original_p = deepcopy(p)
    other = Api()
    try:
        for route in ("instrumentStart", "instrumentInfo", "ports"):
            refused = other.call(route, {})
            assert not refused["ok"] and "另一采集窗口占用" in refused["error"]
        assert not api.call("batchNext", p)["ok"]
        assert not api.call("instrumentPlanReview", {"row": internal_plan("it")})["ok"]
        r = next_(api, p)
        v, s = finished(api, p, r)
        assert (v["points"], s["state"], s["done"]) == (12, "running", 1), s
        original = (tmp_path / r["record"]).read_bytes()
        assert not api.call("deviceQueueAdvance", original_p)["ok"]
        r2 = next_(api, p)
        v, s = finished(api, p, r2)
        assert v["points"] == 20 and s["done"] == 2, s
        hold = next_(api, p)
        assert hold["changedFixture"] and hold["scope"] == E and not api._capture.pending
        assert len(list(tmp_path.glob("*.vlt"))) == 2
        assert not api.call(
            "deviceQueueAdvance",
            dict(p, waitAck={"index": 2, "token": "obsolete"}, port="COM3", scope=E, confirmed=True),
        )["ok"]
        assert not api.call(
            "deviceQueueAdvance",
            dict(
                p,
                waitAck={"index": 2, "token": hold["waiting"]["token"]},
                port="COM1",
                scope=E,
                confirmed=True,
            ),
        )["ok"]
        test_we1_plan.substitute(monkeypatch, originals[2][1])
        r3 = gate(api, p, hold)
        v, s = finished(api, p, r3)
        assert s["done"] == 3 and s["state"] == "running", s
        test_we1_plan.substitute(monkeypatch, originals[3][1])
        r4 = next_(api, p)
        v, s = finished(api, p, r4)
        assert s["state"] == "complete" and s["done"] == 4 and len(list(tmp_path.glob("*.vlt"))) == 4, s
        assert len(api._items) == 4 and (tmp_path / r["record"]).read_bytes() == original
        for j, path in enumerate([r, r2, r3, r4]):
            its, cfg, state = sessions.load(tmp_path / path["record"])
            assert (
                state == "complete"
                and cfg["deviceSequence"]["scope"] == originals[j][0]
                and cfg["deviceSequence"]["plan"]["row"] == originals[j][1]
            )
            assert len(its[0][1][1]) == g["steps"][j]["plan"]["program"]["points"]
        assert device_sequence.owner() is None
    finally:
        other._shutdown()


def test_fault_latch_and_explicit_recovery(api, monkeypatch, tmp_path):
    rows = [(I, internal_plan("it")), (I, internal_plan("lsv")), (I, internal_plan("cv"))]
    g = review(api, rows)
    p = confirmed(api, g)
    a = next_(api, p)
    tag = tmp_path / a["record"]
    finished(api, p, a)
    first = tag.read_bytes()
    actual = dummy.acquire

    def broken(port, *, received, **k):
        count = 0

        def accept(raw, t):
            nonlocal count
            if count == 3:
                raise OSError("simulated input interrupted")
            received(raw, t)
            count += 1

        return actual(port, received=accept, **k)

    monkeypatch.setattr(dummy, "acquire", broken)
    a2 = next_(api, p)
    v, end = finished(api, p, a2)
    assert end["state"] == "stopped" and end["done"] == 1 and not api.call("deviceQueueAdvance", p)["ok"]
    assert (
        len(list(tmp_path.glob("*.vlt"))) == 2
        and sessions.describe(tmp_path / a2["record"])["points"] == 3
        and first == tag.read_bytes()
    )
    fresh = Api()
    monkeypatch.setattr(dummy, "acquire", actual)
    try:
        g2 = ok(fresh, "deviceQueueReview", {"parent": g["key"]})
        assert g2["steps"][0]["state"] == "complete" and g2["steps"][1]["state"] == "pending"
        assert not fresh.call(
            "deviceQueueConfirm",
            dict(key=g2["key"], port="COM3", firstScope=I, confirmed=True, recoveryConfirmed=False),
        )["ok"]
        assert not fresh.call("deviceQueueAdvance", p)["ok"]
        new = confirmed(fresh, g2)
        r = next_(fresh, new)
        assert r["record"] != a2["record"]
        finished(fresh, new, r)
        r = next_(fresh, new)
        assert finished(fresh, new, r)[1]["state"] == "complete" and tag.read_bytes() == first
    finally:
        fresh._shutdown()


def test_reject_on_wait_stop_scope_or_unconfirmed_exit(api, monkeypatch, tmp_path):
    hold = internal_plan("it") | {"waitBefore": "check connections"}
    g = review(api, [(I, hold), (I, internal_plan("lsv"))])
    p = confirmed(api, g)
    assert next_(api, p)["waiting"]["instruction"] == "check connections"
    assert ok(api, "deviceQueueStop", dict(p, record=None))["state"] == "stopped" and not list(
        tmp_path.glob("*.vlt")
    )
    assert not api.call("deviceQueueAdvance", p)["ok"]
    assert not api.call(
        "deviceQueueReview",
        dict(port="COM3", title="x", steps=[dict(row=internal_plan("lsv"), scope="unknown")]),
    )["ok"]
    g = review(api, [(I, internal_plan("it"))])
    p = confirmed(api, g)
    monkeypatch.setattr(capture.device_gate, "blocked", lambda port: True)
    assert not api.call("deviceQueueAdvance", p)["ok"] and worklist.load(g["key"])["state"] == "stopped"
    assert device_sequence.owner() is None and not list(tmp_path.glob("*.vlt"))


def test_corrupt_record_does_not_advance(api, tmp_path):
    import sqlite3

    p = confirmed(api, review(api, [(I, internal_plan("it")), (I, internal_plan("cv"))]))
    r = next_(api, p)
    api._session.thread.join(5)
    ok(api, "poll", {})
    with sqlite3.connect(tmp_path / r["record"]) as db:
        db.execute("update chunks set crc=crc+1 where pos=0")
    end = ok(api, "deviceQueueFinish", dict(p, record=r["record"]))
    assert end["state"] == "stopped" and end["done"] == 0 and end["error"]
    assert not api.call("deviceQueueAdvance", p)["ok"] and len(list(tmp_path.glob("*.vlt"))) == 1


def test_stop_active_windows_prefix_after_one_good_record(api, monkeypatch, tmp_path):
    from voltlab.acquisition.we1_record import verify_stopped

    rows = [(I, internal_plan("it")), (E, test_we1_plan.design("cp")), (E, test_we1_plan.design("cv"))]
    p = confirmed(api, review(api, rows))
    r = next_(api, p)
    finished(api, p, r)
    retained = tmp_path / r["record"]
    old = retained.read_bytes()
    wait = next_(api, p)
    wire, _, _ = test_we1_plan.substitute(monkeypatch, rows[1][1], fault="cp-split")
    at = gate(api, p, wait)
    assert wire.gate.wait(5)
    from tests.desktop.test_we1_live import wait_for_frame

    assert wait_for_frame(api)["points"] == 6
    assert ok(api, "end", {"record": at["record"]})["state"] == "stopped"
    finish = ok(api, "deviceQueueStop", dict(p, record=at["record"]))
    assert finish["state"] == "stopped" and finish["done"] == 1 and len(list(tmp_path.glob("*.vlt"))) == 2
    rec, opts, state = sessions.load(tmp_path / at["record"])
    assert state == "stopped" and len(rec[0][1][1]) == 6 and opts["deviceSequence"]["scope"] == E
    raw = rec[0][0].metadata["WE1 原始记录"]
    assert (
        len(verify_stopped(raw).samples) == 6
        and raw["stop"]["excess_bytes"] == 4
        and retained.read_bytes() == old
    )
    assert not api.call("deviceQueueAdvance", p)["ok"]


def test_index_write_fails_before_driver_thread_and_zero_can_start(api, monkeypatch, tmp_path):
    g = review(api, [(I, internal_plan("it")), (I, internal_plan("cv"))])
    p = confirmed(api, g)
    actual = worklist.save
    attempts = []

    def fail_before_start(group):
        if group["steps"][0]["state"] == "recording":
            attempts.append(group["steps"][0]["file"])
            raise OSError("simulation: storage unavailable")
        return actual(group)

    monkeypatch.setattr(worklist, "save", fail_before_start)
    monkeypatch.setattr(
        dummy, "acquire", lambda *a, **k: pytest.fail("must not start when journal reserve fails")
    )
    assert not api.call("deviceQueueAdvance", p)["ok"] and attempts and not list(tmp_path.glob("*.vlt"))
    assert api._session is None and api._capture.sequence_slot is None and device_sequence.owner() is None
    assert not api.call("deviceQueueAdvance", p)["ok"]


def test_ambiguous_next_or_stale_end_cannot_advance(api):
    g = review(api, [(I, internal_plan("it")), (I, internal_plan("cv"))])
    p = confirmed(api, g)
    r = next_(api, p)
    assert ok(api, "deviceQueueCurrent", p)["record"] == r["record"]
    assert not api.call("deviceQueueFinish", dict(p, record="different.vlt"))["ok"]
    assert not api.call("deviceQueueAdvance", p)["ok"]
    assert finished(api, p, r, stop=True)[1]["state"] == "stopped"


def test_external_RHE_queue_uses_the_frozen_operational_row_not_double_shift(api, monkeypatch, tmp_path):
    from voltlab.experiments.operating_plan import compile_operating_plan
    from voltlab.experiments.station import rebase

    before = test_we1_plan.design("cv")
    before.update(ref={"kind": "total", "offset": "0.300"})
    row = dict(before, basis="rhe", fields=rebase(before, "rhe"))
    g = review(api, [(E, row), (E, row)])
    first = g["steps"][0]["plan"]
    assert (
        first["row"]["basis"] == "rhe"
        and first["coordinateAudit"]["operationalPlan"] == compile_operating_plan(row)["operationalPlan"]
    )
    assert float(first["raw"]["ei"]) == 0 and float(row["fields"]["ei"]) == 0.3
    p = confirmed(api, g)
    for _ in range(2):
        source = compile_operating_plan(row)["operationalPlan"]
        test_we1_plan.substitute(monkeypatch, source)
        start = next_(api, p)
        info, end = finished(api, p, start)
        assert not end["error"] and info["state"] == "complete"
        data, settings, status = sessions.load(tmp_path / start["record"])
        assert status == "complete" and settings["deviceSequence"]["plan"]["row"] == row
        assert data[0][0].metadata["实验方案"] == source and settings["basis"] == "original"
    assert end["state"] == "complete" and end["done"] == 2


@pytest.mark.parametrize("port_failure", [True, False])
def test_close_after_worker_exit_before_receipt(api, monkeypatch, tmp_path, port_failure):
    import json

    from tests.desktop.test_it_charge_endpoint import design
    from voltlab.workflow import we1_live

    def failed(*args, trace, **kwargs):
        trace.update(opened=False, closed=True)
        raise OSError("COM3 open timed out (121)")

    monkeypatch.setattr(we1_live, "_local", failed)
    head = (E, design()) if port_failure else (I, internal_plan("it"))
    group = review(api, [head, (I, internal_plan("it"))])
    args = confirmed(api, group)
    next_(api, args)
    api._session.thread.join(5)
    assert not api._session.thread.is_alive()
    api._shutdown()
    saved = json.loads(next(tmp_path.rglob("Sequences/*.json")).read_text(encoding="utf8"))
    assert saved["state"] == "stopped" and device_sequence.owner() is None
    first, second = saved["steps"]
    assert second["state"] == "pending" and not second.get("file")
    if port_failure:
        assert first["state"] == "error" and "121" in first["error"]
        assert not list(tmp_path.glob("*.vlt"))
    else:
        assert first["state"] == "complete" and first["points"] > 0
        assert len(list(tmp_path.glob("*.vlt"))) == 1
