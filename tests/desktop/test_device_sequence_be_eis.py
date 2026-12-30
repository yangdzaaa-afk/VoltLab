"""Real foreground queue with real local BE and EIS driver bytes, never a COM port."""

import itertools
import json
import sqlite3
from threading import Event

import pytest

from tests.acquisition.test_frequency import CAL
from tests.desktop import test_external_low_frequency, test_we1_live
from tests.desktop.test_be_endpoint import row as be_row
from tests.desktop.test_be_endpoint import wirepoints
from tests.desktop.test_device_sequence import (
    E,
    I,
    confirmed,
    finished,
    gate,
    next_,
    ok,
    review,
)
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_planned_capture import plan as internal_plan
from voltlab.acquisition import dummy, we1_check
from voltlab.acquisition.we1_record import verify
from voltlab.desktop.controllers import device_sequence
from voltlab.workflow import sessions, worklist

INTERNAL_ACQUIRE = dummy.acquire


def eis_row():
    row = internal_plan("eis")
    row["fields"].update(low="0.1", high="100", ppd="5")
    return row


def eis_peer(monkeypatch, offer, *, cut=None, short=False):
    # Use the independently replayed actual external low-frequency fixture.
    from voltlab.acquisition import chi660, external_impedance

    program = external_impedance.resolve(offer["program"]["externalImpedance"])
    spec = program.from_adc(CAL, external=True)
    frames = [test_external_low_frequency.raw_window(spec, i+1)
              for i in range(program.count if cut is None else cut)]
    if short:
        frames[-1] = frames[-1][:25]
    peer = test_external_low_frequency.Peer(program, frames, cached=True, n=cut, expect_exit=not short)
    monkeypatch.setattr(test_external_low_frequency, "PORT", "COM3")
    test_external_low_frequency.substitute(monkeypatch, peer)
    if short:
        clock = [0.0]
        monkeypatch.setattr(chi660, "perf_counter", lambda: clock[0])
        monkeypatch.setattr(chi660, "sleep", lambda dt: clock.__setitem__(0, clock[0]+dt))
    return peer, frames


def test_actual_queue_be_ratio_charge_and_low_eis(api, monkeypatch, tmp_path):
    first = internal_plan("it")
    ratio = be_row(rhe=True)
    charge = be_row(ratio="0", charge="0.00000015")
    eis = eis_row()
    rows = [(I, first), (E, ratio), (E, charge), (E, eis)]
    g = review(api, rows)
    assert not list(tmp_path.glob("*.vlt"))
    for s in g["steps"][1:3]:
        assert s["plan"]["program"]["points"] is None
        assert s["plan"]["endpointGuardPoints"] == 20
        assert s["plan"]["endpointGuardSeconds"] == 4
    assert g["steps"][3]["plan"]["frequencyHz"][-1] < 1.0
    p = confirmed(api, g)
    r0 = next_(api, p)
    _, out = finished(api, p, r0)
    assert out["done"] == 1
    before = (tmp_path/r0["record"]).read_bytes()
    hold = next_(api, p)
    assert hold["changedFixture"] and hold["scope"] == E
    assert not api.call("deviceQueueAdvance", dict(p, waitAck={"index": 1, "token": "wrong"},
        port="COM3", scope=E, confirmed=True))["ok"]
    # Strict current-ratio comparison: equality at second point, true cutoff
    # at third. Pause the synthetic wire before third point to exercise the
    # real live analysis update and bookmark without losing the frozen audit.
    v = 10/32768*1e-4
    wire, spec = wirepoints(monkeypatch, ratio, [8*v, -4*v, 2*v])
    original = wire.read
    hit, release = Event(), Event()
    count_clock = itertools.count()
    monkeypatch.setattr(we1_check, "perf_counter", lambda: next(count_clock)*.001)

    def delayed(n):
        if wire.started and len(wire.rx) == spec.size and not hit.is_set():
            hit.set()
            assert release.wait(12)
        return original(n)

    monkeypatch.setattr(wire, "read", delayed)
    try:
        r1 = gate(api, p, hold)
        assert hit.wait(5)
        assert test_we1_live.wait_for_frame(api)["points"] == 2
        config = dict(mode="raw", paper={}, limit=100, basis="rhe", area="99",
                      deviceSequence={"bad": True}, plannedDeviceCheck={"bad": True})
        assert ok(api, "configureLive", {"o": config})["revision"] >= 1
        mark = ok(api, "pin", {"note": "BE before threshold"})
        assert type(mark) is int
    finally:
        release.set()
    status, out = finished(api, p, r1)
    assert (status["points"], out["state"], out["done"]) == (3, "running", 2), out
    assert wire.stops == 2 and not wire.steps
    items, opts, state = sessions.load(tmp_path/r1["record"])
    assert state == "complete" and opts["basis"] == "original" and opts["area"] == ""
    assert opts["deviceSequence"]["plan"] == g["steps"][1]["plan"]
    assert opts["plannedDeviceCheck"] == g["steps"][1]["plan"]
    assert items[0][0].metadata["截止证据"]["reasons"] == ["ratio"]
    assert len(verify(items[0][0].metadata["WE1 原始记录"]).samples) == 3

    # Same fixture: no new confirmation dialog, new one-use authorization.
    wire, _ = wirepoints(monkeypatch, charge, [1e-6, 1e-6])
    r2 = next_(api, p)
    status, out = finished(api, p, r2)
    assert (status["points"], out["done"]) == (2, 3)
    items, cfg, state = sessions.load(tmp_path/r2["record"])
    assert state == "complete" and items[0][0].metadata["截止证据"]["reasons"] == ["charge"]
    assert cfg["deviceSequence"]["scope"] == E and wire.stops == 2 and not wire.steps

    peer, frames = eis_peer(monkeypatch, g["steps"][3]["plan"])
    r3 = next_(api, p)
    status, out = finished(api, p, r3)
    assert out["state"] == "complete" and out["done"] == 4 and not peer.steps
    items, cfg, state = sessions.load(tmp_path/r3["record"])
    assert state == "complete" and items[0][0].frames == tuple(frames)
    assert cfg["capture"]["origin"] == "we1-impedance"
    assert cfg["deviceSequence"]["plan"] == g["steps"][3]["plan"]
    assert len(list(tmp_path.glob("*.vlt"))) == 4
    assert (tmp_path/r0["record"]).read_bytes() == before
    assert device_sequence.owner() is None
    history = worklist.details(worklist.load(g["key"]))
    assert history["steps"][1]["variableEndpoint"] and history["steps"][1]["guardPoints"] == 20
    assert history["steps"][1]["recordedPoints"] == 3 and history["steps"][2]["recordedPoints"] == 2
    assert history["steps"][3]["kind"] == "Z"


@pytest.mark.parametrize("fault", ["guard20", "deadline", "operator", "exit", "first"])
def test_be_queue_faults_never_authorize_next_step(api, monkeypatch, tmp_path, fault):
    be = be_row(ratio="20", charge="0.000000001" if fault == "first" else "")
    g = review(api, [(E, be), (E, be_row())])
    p = confirmed(api, g)
    if fault == "guard20":
        values, wire_fault = [1e-6]*20, ""
    elif fault == "deadline":
        values, wire_fault = [1e-6]*3, "short"
    elif fault == "operator":
        values, wire_fault = [1e-6]*3, "stop"
    elif fault == "exit":
        values, wire_fault = [1e-6, 0], "exit"
    else:
        values, wire_fault = [1e-6], ""
    wire, _ = wirepoints(monkeypatch, be, values, fault=wire_fault)
    r = next_(api, p)
    if fault == "operator":
        assert wire.gate.wait(5)
        status = ok(api, "end", {"record": r["record"]})
        assert status["state"] == "stopped"
        out = ok(api, "deviceQueueStop", dict(p, record=r["record"]))
    else:
        status, out = finished(api, p, r)
        assert status["state"] == "error", status
    assert out["state"] == "stopped" and out["done"] == 0
    assert not api.call("deviceQueueAdvance", p)["ok"] and device_sequence.owner() is None
    items, cfg, state = sessions.load(tmp_path/r["record"], single_input=True)
    assert state == ("stopped" if fault == "operator" else "incomplete")
    assert cfg["deviceSequence"]["scope"] == E and len(items[0][1][1]) == len(values)
    assert len(list(tmp_path.glob("*.vlt"))) == 1
    saved = worklist.load(g["key"])
    assert saved["steps"][0]["state"] == state and saved["steps"][1]["state"] == "pending"
    if fault == "guard20":
        assert "20 点保护" in saved["steps"][0]["error"]
    if fault == "deadline":
        assert "超时" in saved["steps"][0]["error"]
    if fault == "exit":
        assert items[0][0].metadata["退出序列"] == "未确认"
    if fault == "first":
        assert "首点" in saved["steps"][0]["error"]


def test_be_record_tampering_blocks_queue(api, monkeypatch, tmp_path):
    d = be_row()
    g = review(api, [(E, d), (E, be_row())])
    p = confirmed(api, g)
    wirepoints(monkeypatch, d, [1e-6, 0])
    r = next_(api, p)
    api._session.thread.join(6)
    assert ok(api, "poll")["state"] == "complete"
    with sqlite3.connect(tmp_path/r["record"]) as db:
        meta = json.loads(db.execute("select meta from run").fetchone()[0])
        meta[0][6]["截止证据"]["index"] = 1
        db.execute("update run set meta=?", (json.dumps(meta, ensure_ascii=False),))
    out = ok(api, "deviceQueueFinish", dict(p, record=r["record"]))
    assert out["state"] == "stopped" and out["done"] == 0 and out["error"]
    assert not api.call("deviceQueueAdvance", p)["ok"]


def test_short_low_eis_record_stops_queue(api, monkeypatch, tmp_path):
    g = review(api, [(E, eis_row()), (E, be_row())])
    p = confirmed(api, g)
    peer, frames = eis_peer(monkeypatch, g["steps"][0]["plan"], cut=2, short=True)
    r = next_(api, p)
    status, out = finished(api, p, r)
    assert out["state"] == "stopped" and out["done"] == 0 and not peer.steps
    items, cfg, state = sessions.load(tmp_path/r["record"], single_input=True)
    assert status["state"] == "error" and status["error"]
    assert state == "incomplete" and items[0][0].frames == (frames[0],)
    assert items[0][0].metadata["退出序列"] == "未确认"
    assert cfg["deviceSequence"]["scope"] == E and status["points"] == 1
    assert not api.call("deviceQueueAdvance", p)["ok"]


def test_actual_endpoint_on_last_allowed_point_is_not_guard_expiry(api, monkeypatch, tmp_path):
    d = be_row(ratio="20")
    g = review(api, [(E, d), (E, be_row())])
    p = confirmed(api, g)
    wire, _ = wirepoints(monkeypatch, d, [1e-6]*19 + [0])
    r = next_(api, p)
    status, out = finished(api, p, r)
    assert status["state"] == "complete" and status["points"] == 20
    assert out["state"] == "running" and out["done"] == 1 and not wire.steps
    items, _, state = sessions.load(tmp_path/r["record"])
    assert state == "complete" and items[0][0].metadata["截止证据"]["index"] == 20
    assert ok(api, "deviceQueueStop", dict(p, record=None))["state"] == "stopped"


def test_internal_low_eis_real_packets_then_external_gate(api, monkeypatch, tmp_path):
    from contextlib import contextmanager

    from tests.acquisition.test_frequency import FW, RATIO, TEST, waveform
    from tools.verify.acquisition.replies import Replies
    from voltlab.acquisition import chi660
    from voltlab.acquisition.checks import lockin

    g = review(api, [(I, eis_row()), (E, be_row())])
    p = confirmed(api, g)
    program = dummy.resolve(g["steps"][0]["plan"]["program"]["internal"])
    spec = program.from_adc(CAL)
    frames = [waveform(spec, i+1) for i in range(program.count)]
    packets = [(k, TEST if k == dummy.CHECK else b"\xd4\0" if k == lockin.WAVE_QUERY else b"")
               for k, _ in program.setup(RATIO)]
    for i, position in enumerate(program.positions()):
        packets.extend((k, frames[i] if k[:2] in (b"5\0", b"c\0", b"d\0") else b"")
                       for k, _ in program.steps(i, position, RATIO))
    packets.extend((k, b"") for k, _ in program.finish())
    peer = Replies([(b"\x55\xaa"+k, raw) for k, raw in packets])

    @contextmanager
    def isolated(port, *, confirmed, trace):
        assert port == "COM3" and confirmed is True
        trace["firmware"] = FW
        link = chi660.Link(peer, trace)
        link.read_calibration = lambda: (RATIO, CAL)
        link.profile = lambda: 0
        try:
            yield link
        finally:
            trace["closed"] = True

    monkeypatch.setattr(dummy, "acquire", INTERNAL_ACQUIRE)
    monkeypatch.setattr(dummy, "isolated", isolated)
    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    r = next_(api, p)
    status, out = finished(api, p, r)
    assert out["done"] == 1 and out["state"] == "running" and not peer.steps
    assert status["points"] == program.count
    items, cfg, state = sessions.load(tmp_path/r["record"])
    assert state == "complete" and cfg["deviceSequence"]["scope"] == I
    assert items[0][0].metadata["内置电阻"] is True and items[0][0].frames == tuple(frames)
    hold = next_(api, p)
    assert hold["changedFixture"] and hold["scope"] == E
    assert ok(api, "deviceQueueStop", dict(p, record=None))["state"] == "stopped"
    assert len(list(tmp_path.glob("*.vlt"))) == 1


def test_unreviewed_be_and_eis_parameters_do_not_gain_queue_authority(api, monkeypatch, tmp_path):
    from voltlab.desktop.controllers import capture

    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("review must not enumerate USB"))
    bad_be = be_row()
    bad_be["fields"]["preTime"] = ".01"
    bad_eis = eis_row()
    bad_eis["fields"]["high"] = "1"
    for scope, row in ((E, bad_be), (I, be_row()), (E, bad_eis)):
        request = {"port": "COM3", "title": "invalid", "steps": [{"row": row, "scope": scope}]}
        assert not api.call("deviceQueueReview", request)["ok"]
    assert api._capture.plan_offer is None and api._capture.we1_review is None
    assert api._session is None and not list(tmp_path.glob("*.vlt"))


def test_be_two_stage_queue(api, monkeypatch, tmp_path):
    from tests.desktop.test_be_endpoint import two_stage

    d = be_row()
    d["fields"].update(preTime=".5", pre="-.005", beGuard="1.2")
    g = review(api, [(E, d), (E, be_row())])
    p = confirmed(api, g)
    wire = two_stage(monkeypatch, d)
    r = next_(api, p)
    status, out = finished(api, p, r)
    assert not wire.steps and wire.stops == 4
    assert status["state"] == "complete" and out["state"] == "running" and out["done"] == 1, out
    assert ok(api, "deviceQueueStop", dict(p, record=None))["state"] == "stopped"
