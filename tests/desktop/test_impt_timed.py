"""Common editor through real Link, injected clock/bytes, VLT reopening."""

from copy import deepcopy
from threading import Event

import numpy as np
import pytest

from tests.acquisition.test_impt_clock import CASES
from tests.acquisition.test_spectral import point
from tests.desktop.test_external_impedance import PORT, SCOPE, call, setup_peer
from tests.desktop.test_external_impedance import api as imported_api
from tests.experiments.test_station import setup_row
from voltlab.acquisition import external_impedance
from voltlab.acquisition.checks import impt_clock, spectral
from voltlab.desktop.controllers import capture
from voltlab.workflow import external_impedance_record, sessions
from voltlab.workflow.instrument import InstrumentStream

api = imported_api


def design(spacing=1, duration=5, rhe=False):
    row = setup_row("impt")
    row.update(name="synthetic IMPT time", version=2, basis="rhe" if rhe else "raw",
               ref={"kind": "total", "offset": "0.3"} if rhe else {}, area="")
    row["fields"].update(ei=".3" if rhe else "0", freq="2000", amp="5",
                         zdt=str(spacing), duration=str(duration), zcycles="1", qt="0",
                         auto="off", sens="0.0001", bias="off")
    return row


def review(api, row):
    assert call(api, "instrumentPlanTargets", {"method": "impt"}) == [SCOPE]
    offer = call(api, "instrumentPlanReview", {"row": row, "scope": SCOPE})
    assert offer["program"]["points"] is None
    assert offer["ending"] == "native-timed-window"
    assert offer["endpointGuardPoints"] == 20 and offer["endpointGuardSeconds"] == 30
    return offer


def start(api, offer):
    return call(api, "instrumentPlanStart", dict(token=offer["token"], port=PORT, confirmed=True,
                paper={}, scope=SCOPE, acceptVariableEndpoint=True))


def peer(monkeypatch, offer, times):
    p = external_impedance.resolve(offer["program"]["externalImpedance"])
    assert type(p) is spectral.Timed
    fixed = spectral.Check("IMPT", 2000, 5, 0, True)
    frames = [point(fixed, .01 * (i+1)) for i in range(len(times))]
    wire = setup_peer(monkeypatch, p, frames, stop_after=len(times))
    timeline = [0.0]
    previous = 0.0
    for ms in times:
        arrival = (ms - 1) / 1000
        decision = ms / 1000 + 0.0000001
        timeline.extend([previous, arrival, decision])
        previous = decision
    iterator = iter(timeline)
    monkeypatch.setattr(spectral, "perf_counter", lambda: next(iterator))
    monkeypatch.setattr(spectral, "sleep", lambda _: None)
    return wire, frames


@pytest.mark.parametrize("index,rhe", [(0, False), (1, True), (2, False), (5, False), (6, False), (8, False)])
def test_origin_time_policy_actual_bytes_reopen(api, monkeypatch, tmp_path, index, rhe):
    spacing, duration, times, accepted, logical = CASES[index]
    d = design(spacing / 1000, duration / 1000, rhe)
    offer = review(api, d)
    wire, frames = peer(monkeypatch, offer, times)
    r = start(api, offer)
    api._session.thread.join(8)
    status = call(api, "poll")
    assert status["state"] == "complete", (status.get("error"), api._session.trace.get("error"))
    assert status["points"] == len(accepted) and not wire.steps
    assert api._session.trace["exit_sequence"] == "sent" and api._session.trace["closed"]
    items, settings, state = sessions.load(tmp_path / r["record"])
    assert state == "complete" and len(items) == 3 and settings["plannedDeviceCheck"]["row"] == d
    for name, (kind, x, y, _) in items:
        assert kind == "ZT" and np.isfinite(y).all()
        assert name.frames == tuple(frames[k-1] for k in accepted)
        assert x.tolist() == [(times[k-1]-1)/1000 for k in accepted]
        assert name.source["原厂逻辑时间 / s"].tolist() == logical
        audit = name.metadata["定时窗核查"]
        assert [z["index"] for z in audit if z["stored"]] == accepted
        assert [z["raw_hex"] for z in audit if not z["stored"]] == [
            frames[k].hex() for k in range(len(frames)) if k+1 not in accepted
        ]
        assert name.metadata["计划点数"] is None
    assert call(api, "restore", r["record"])[2] == "complete"
    bad = deepcopy(items)
    bad[0][0].metadata["定时窗核查"][-1]["native_seconds"] += 1
    with pytest.raises(ValueError, match="逻辑时间"):
        external_impedance_record.verify(bad, settings, state)


def test_real_operator_stop_waits_full_current_window(api, monkeypatch, tmp_path):
    offer = review(api, design(1, 9))
    wire, frames = peer(monkeypatch, offer, [2900, 5500])
    hit, release = Event(), Event()
    original = InstrumentStream._sample
    def sample(self, raw, elapsed):
        original(self, raw, elapsed)
        if self.count == 2:
            hit.set()
            assert release.wait(5)
    monkeypatch.setattr(InstrumentStream, "_sample", sample)
    r = start(api, offer)
    try:
        assert hit.wait(5), api._session.error
        api._session.request_stop()
        release.set()
        api._session.thread.join(8)
        status = call(api, "poll")
        assert status["state"] == "stopped", status
        assert not wire.steps
        items, _, state = sessions.load(tmp_path/r["record"])
        assert state == "stopped"
        assert items[0][0].frames == tuple(frames)
        assert items[0][0].metadata["定时结束"] is None
        assert items[0][0].metadata["计划点数"] is None
    finally:
        release.set()


def test_extended_fractional_schedule_and_three_channel_reopen(api, monkeypatch, tmp_path):
    d = design(2.5, 48)
    offer = call(api, "instrumentPlanReview", {"row": d, "scope": SCOPE})
    assert offer["endpointGuardPoints"] > 20 and offer["endpointGuardSeconds"] > 48
    assert offer["spacingSeconds"] == 2.5 and offer["program"]["points"] is None
    times = list(range(2200, 55000, 2200))
    clock = impt_clock.Clock(2500, 48000)
    chosen = []
    for j, t in enumerate(times):
        decision = clock.feed(t)
        if decision.stored:
            chosen.append(j)
        if decision.ending:
            break
    assert decision.ending and j >= 20
    wire, frames = peer(monkeypatch, offer, times[:j + 1])
    r = start(api, offer)
    api._session.thread.join(10)
    assert api._session.state == "complete", api._session.error
    assert not wire.steps and api._session.trace["closed"]
    items, _, state = sessions.load(tmp_path / r["record"], single_input=True)
    assert state == "complete" and len(items) == 3
    for name, (_, x, _, _) in items:
        assert name.frames == tuple(frames[i] for i in chosen)
        assert name.metadata["保护窗数"] == offer["endpointGuardPoints"]
        assert len(name.metadata["定时窗核查"]) == j + 1
        assert x[-1] > 48


def test_attempt_guard_not_complete(api, monkeypatch, tmp_path):
    offer = review(api, design(4, 9))
    # Faster-than-plausible memory transport is a negative test: a hard
    # window cap must stop without pretending that requested time elapsed.
    wire, frames = peer(monkeypatch, offer, [1000+i*200 for i in range(20)])
    r = start(api, offer)
    api._session.thread.join(8)
    assert api._session.trace["closed"] and not wire.steps
    assert api._session.state == "error"
    items, _, state = sessions.load(tmp_path/r["record"], single_input=True)
    assert state == "incomplete"
    assert len(items[0][0].metadata["定时窗核查"]) == impt_clock.MAX_ATTEMPTS
    assert len(items[0][0].frames) == 1


def test_plan_scope_guards_and_dual_confirmation(api, monkeypatch):
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("no enumeration before review"))
    edge = design()
    edge["fields"]["ei"] = ".01"
    assert review(api, edge)["program"]["externalImpedance"]["dc_mv"] == 10
    for fields in (dict(zdt="2.0001"), dict(duration="3600"), dict(duration="1"), dict(ei=".010001"),
                   dict(freq="3000"), dict(zcycles="2"), dict(amp="10"), dict(auto="on")):
        d = design()
        d["fields"].update(fields)
        assert not api.call("instrumentPlanReview", {"row": d})["ok"]
    q = review(api, design())
    assert not api.call("instrumentPlanStart", dict(token=q["token"], port=PORT, confirmed=True,
                       scope=SCOPE, paper={}))["ok"]
    assert not api.call("instrumentPlanReview", {"row": design(), "scope": "internal-resistor-only"})["ok"]
    r = call(api, "instrumentWe1PlanReview", {"row": design()})
    assert not api.call("instrumentWe1PlanStart", dict(row=design(), token=r["token"], port=PORT,
                      target="local", we1Connected=True))["ok"]


def test_operator_stop_during_full_wire_window_keeps_that_window(api, monkeypatch, tmp_path):
    offer = review(api, design(1, 9))
    wire, frames = peer(monkeypatch, offer, [2900, 5500])
    hit, release = Event(), Event()
    read = wire.read
    full = 0
    def read_with_gate(n):
        nonlocal full
        if len(wire.rx) == spectral.WINDOW_SIZE:
            full += 1
            if full == 2:
                hit.set()
                assert release.wait(5)
        return read(n)
    wire.read = read_with_gate
    r = start(api, offer)
    try:
        assert hit.wait(5), api._session.error
        assert api._session.count == 1
        api._session.request_stop()
        release.set()
        api._session.thread.join(8)
        status = call(api, "poll")
        assert status["state"] == "stopped", status
        assert not wire.steps and status["points"] == 2
        items, _, state = sessions.load(tmp_path/r["record"])
        assert state == "stopped" and items[0][0].frames == tuple(frames)
        assert items[0][0].metadata["请求停止时已收点数"] == 1
        assert items[0][0].metadata["停止后收齐点数"] == 1
    finally:
        release.set()


def test_elapsed_guard_retains_the_unaccepted_complete_wire_window(api, monkeypatch, tmp_path):
    offer = review(api, design(1, 9))
    wire, frames = peer(monkeypatch, offer, [2900, 31000])
    r = start(api, offer)
    api._session.thread.join(8)
    assert not wire.steps and api._session.state == "error"
    items, _, state = sessions.load(tmp_path/r["record"], single_input=True)
    assert state == "incomplete" and items[0][0].frames == (frames[0],)
    assert items[0][0].metadata["定时异常原码"]["raw_hex"] == frames[1].hex()
