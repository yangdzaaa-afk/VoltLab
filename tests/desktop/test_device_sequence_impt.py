"""Foreground IMPT queue with original timed decisions and real injected Link bytes."""

import json
import sqlite3
from threading import Event

import pytest

from tests.acquisition.test_impt_clock import CASES
from tests.desktop import test_external_impedance, test_impt_timed
from tests.desktop.test_device_sequence import E, I, finished, gate, next_, ok, review
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_planned_capture import plan as internal_plan
from voltlab.acquisition.checks import spectral
from voltlab.desktop.controllers import capture, device_sequence
from voltlab.workflow import sessions, worklist


def confirmed(api, group):
    current = next(s for s in group["steps"] if s["state"] == "pending")
    args = dict(key=group["key"], port=group["port"], firstScope=current["scope"],
                confirmed=True, recoveryConfirmed=bool(group["parent"]))
    # Overall authorization is insufficient for the native timed window rule.
    assert not api.call("deviceQueueConfirm", args)["ok"]
    assert not api.call("deviceQueueConfirm", dict(args, acceptTimedEndpoint=False))["ok"]
    return ok(api, "deviceQueueConfirm", dict(args, acceptTimedEndpoint=True))


def source(monkeypatch, offer, times):
    # The existing real Link peer for the standalone timed path is reused;
    # this queue's approved port is COM3, never a physical serial port.
    monkeypatch.setattr(test_external_impedance, "PORT", "COM3")
    return test_impt_timed.peer(monkeypatch, offer, times)


def planned(case, rhe=False):
    spacing, duration, times, stored, logical = CASES[case]
    return test_impt_timed.design(spacing/1000, duration/1000, rhe), times, stored, logical


def test_impt_queue_native_variable_points_and_fixture_switch(api, monkeypatch, tmp_path):
    first, times1, stored1, logical1 = planned(1, True)  # 4 windows, only 2 stored
    second, times2, stored2, logical2 = planned(0)      # 3 windows, all 3 stored
    second["fields"]["freq"] = "8192"
    g = review(api, [(E, first), (E, second), (I, internal_plan("it"))])
    assert g["steps"][1]["plan"]["sampleClockTicks"] == 152
    for step in g["steps"][:2]:
        f = step["plan"]
        assert f["program"]["points"] is None and f["ending"] == "native-timed-window"
        assert f["endpointGuardPoints"] == 20 and f["endpointGuardSeconds"] == 30
    assert not list(tmp_path.glob("*.vlt"))
    p = confirmed(api, g)
    first_token = dict(p)
    names = []
    for j, (times, selected, logical) in enumerate([(times1, stored1, logical1), (times2, stored2, logical2)]):
        wire, frames = source(monkeypatch, g["steps"][j]["plan"], times)
        r = next_(api, p)
        status, out = finished(api, p, r)
        assert status["state"] == "complete" and status["points"] == len(selected) and not wire.steps
        assert out["state"] == "running" and out["done"] == j+1
        names.append(r["record"])
        items, opts, state = sessions.load(tmp_path/r["record"])
        assert state == "complete" and len(items) == 3 and opts["basis"] == "original"
        assert opts["deviceSequence"]["plan"] == g["steps"][j]["plan"]
        for name, (kind, x, _, _) in items:
            assert kind == "ZT" and len(x) == len(selected)
            assert name.frames == tuple(frames[k-1] for k in selected)
            assert name.source["原厂逻辑时间 / s"].tolist() == logical
            assert name.metadata["定时结束"] == "native-stored-time"
            audit = name.metadata["定时窗核查"]
            assert len(audit) == len(times) and [e["index"] for e in audit if e["stored"]] == selected
            assert name.metadata["计划点数"] is None
        summary = sessions.describe(tmp_path/r["record"])
        assert summary["expected"] is None and summary["points"] == len(selected)
        assert summary["integrity"]["plan"] == "variable"
        assert not summary["integrity"]["independent"]  # synchronous three channels, never sum their points
        if j == 0:
            first_bytes = (tmp_path/r["record"]).read_bytes()
            assert not api.call("deviceQueueAdvance", first_token)["ok"]
        history = worklist.details(worklist.load(g["key"]))["steps"][j]
        assert history["timedWindow"] and history["guardWindows"] == 20
        assert history["recordedPoints"] == len(selected)
    hold = next_(api, p)
    assert hold["changedFixture"] and hold["scope"] == I
    assert len(list(tmp_path.glob("*.vlt"))) == 2
    assert not api.call("deviceQueueAdvance", dict(p, waitAck=dict(index=2, token="wrong"),
        port="COM3", scope=I, confirmed=True))["ok"]
    third = gate(api, p, hold)
    status, out = finished(api, p, third)
    assert status["state"] == "complete" and out["state"] == "complete" and out["done"] == 3
    assert len(list(tmp_path.glob("*.vlt"))) == 3
    assert (tmp_path/names[0]).read_bytes() == first_bytes and device_sequence.owner() is None


@pytest.mark.parametrize("fault", ["windows", "elapsed", "short"])
def test_impt_guards_and_transport_loss_do_not_advance(api, monkeypatch, tmp_path, fault):
    d = test_impt_timed.design(4 if fault == "windows" else 1, 9)
    g = review(api, [(E, d), (E, test_impt_timed.design())])
    p = confirmed(api, g)
    if fault == "windows":
        times = [1000+i*200 for i in range(20)]
    elif fault == "elapsed":
        times = [2900, 31000]
    else:
        times = [2900, 5500]
    wire, frames = source(monkeypatch, g["steps"][0]["plan"], times)
    if fault == "short":
        index = [i for i, (_, raw) in enumerate(wire.steps) if len(raw) == spectral.WINDOW_SIZE][-1]
        packet, raw = wire.steps[index]
        wire.steps[index] = (packet, raw[:-2])
        # Unknown wire boundary: driver must not issue another transaction.
        del wire.steps[index+1:]
    r = next_(api, p)
    # The 20-window case does real FFT/recomputation and durable writes;
    # this is only the test join timeout, not a device protection setting.
    status, out = finished(api, p, r, timeout=20)
    assert status["state"] == "error" and out["state"] == "stopped" and out["done"] == 0, (status,out)
    assert not wire.steps and not api.call("deviceQueueAdvance", p)["ok"]
    items, cfg, state = sessions.load(tmp_path/r["record"], single_input=True)
    assert state == "incomplete" and len(items) == 3
    expected_frame = frames[15] if fault == "windows" else frames[0]
    assert cfg["deviceSequence"]["scope"] == E and items[0][0].frames == (expected_frame,)
    meta = items[0][0].metadata
    assert meta["定时结束"] is None and meta["计划点数"] is None
    if fault == "windows":
        assert len(meta["定时窗核查"]) == 20 and "保护" in out["error"]
        assert [x["index"] for x in meta["定时窗核查"] if x["stored"]] == [16]
    if fault == "elapsed":
        assert meta["定时异常原码"]["raw_hex"] == frames[1].hex()
    if fault == "short":
        assert meta["定时未完成窗"] == frames[1][:8].hex()
        assert meta["退出序列"] == "未确认"
    saved = worklist.load(g["key"])
    assert saved["steps"][0]["state"] == "incomplete" and saved["steps"][1]["state"] == "pending"
    assert len(list(tmp_path.glob("*.vlt"))) == 1


@pytest.mark.parametrize("final_window", [False, True])
def test_impt_operator_stop_never_continues_even_when_last_window_ends(api, monkeypatch, tmp_path, final_window):
    d = test_impt_timed.design(1, 5 if final_window else 9)
    times = [2900,5500,8100] if final_window else [2900,5500]
    g = review(api, [(E, d), (E, test_impt_timed.design())])
    p = confirmed(api, g)
    wire, frames = source(monkeypatch, g["steps"][0]["plan"], times)
    hit, release = Event(), Event()
    read = wire.read
    full = 0
    def gated(n):
        nonlocal full
        if len(wire.rx) == spectral.WINDOW_SIZE:
            full += 1
            if full == len(times):
                hit.set()
                assert release.wait(10)
        return read(n)
    wire.read = gated
    try:
        r = next_(api, p)
        assert hit.wait(8)
        api._session.request_stop()
        release.set()
        # Intentionally report through ordinary finish, not deviceQueueStop:
        # even a race with a final native endpoint cannot advance.
        status, out = finished(api, p, r)
        assert status["state"] == ("complete" if final_window else "stopped"), status
        assert out["state"] == "stopped" and out["done"] == int(final_window)
        assert not api.call("deviceQueueAdvance", p)["ok"] and not wire.steps
        items, _, state = sessions.load(tmp_path/r["record"], single_input=True)
        assert state == status["state"] and items[0][0].frames == tuple(frames)
        assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    finally:
        release.set()


def test_impt_timing_tamper_does_not_advance(api, monkeypatch, tmp_path):
    d, times, _, _ = planned(1)
    g = review(api, [(E,d),(E,test_impt_timed.design())])
    p = confirmed(api, g)
    source(monkeypatch, g["steps"][0]["plan"], times)
    r = next_(api,p)
    api._session.thread.join(8)
    assert ok(api,"poll")["state"] == "complete"
    with sqlite3.connect(tmp_path/r["record"]) as db:
        meta = json.loads(db.execute("select meta from run").fetchone()[0])
        meta[0][6]["定时窗核查"][-1]["native_seconds"] += 1
        db.execute("update run set meta=?", (json.dumps(meta, ensure_ascii=False),))
    end = ok(api, "deviceQueueFinish", dict(p, record=r["record"]))
    assert end["state"] == "stopped" and end["done"] == 0 and end["error"]
    assert not api.call("deviceQueueAdvance",p)["ok"]


def test_impt_queue_rejects_unreviewed_domain_and_clamp(api, monkeypatch, tmp_path):
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("review must not enumerate"))
    extended = test_impt_timed.design(2, 90)
    group = review(api, [(E, extended)])
    assert group["steps"][0]["plan"]["endpointGuardSeconds"] > 90
    assert group["steps"][0]["plan"]["endpointGuardPoints"] > 20
    for scope, patch in [(I,{}),(E,{"zdt":"2.0001"}),(E,{"duration":"3600"}),(E,{"freq":"1000"})]:
        d = test_impt_timed.design()
        d["fields"].update(patch)
        assert not api.call("deviceQueueReview", dict(port="COM3",title="unsupported",
            steps=[dict(row=d,scope=scope)]))["ok"]
    assert api._capture.plan_offer is None and api._capture.we1_review is None
    assert api._session is None and not list(tmp_path.glob("*.vlt"))
