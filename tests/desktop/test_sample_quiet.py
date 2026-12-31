"""Quiet bias belongs to the programmed row, never to the sample curve."""

from copy import deepcopy

import pytest

from tests.desktop.test_sample_route import Replay, call, design
from tests.desktop.test_sample_scan import peer, scan
from voltlab.acquisition import ocpt_run
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments import sample_route
from voltlab.workflow import sessions


def row_for(method, seconds="2"):
    row = design() if method == "it" else scan(method, method == "lsv")
    row["fields"]["qt"] = seconds
    return row


@pytest.mark.parametrize("method", ["it", "cv", "lsv"])
def test_default_quiet_preserves_primary_timebase_and_raw_dac(method):
    row = row_for(method)
    original = deepcopy(row)
    native, program, audit = sample_route.resolve(row)
    zero, before, _ = sample_route.resolve(row_for(method, "0"))
    assert original == row and audit["inputPlan"] == row
    assert program["quietSeconds"] == 2 and "quietSeconds" not in before
    assert native.request == zero.request and native.timing == zero.timing
    assert program["points"] == before["points"]
    assert native.setup[:18] == zero.setup[:18] and native.setup[22:] == zero.setup[18:]
    assert native.setup[18:21] == (*zero.setup[9:11], (ocpt_run._packet(5, 32768, 0), 2))
    assert native.setup[21] == (zero.setup[17][0][:-2] + bytes([5, 0]), 100)
    assert native.finish == zero.finish


@pytest.mark.parametrize("method", ["it", "cv", "lsv"])
@pytest.mark.parametrize("fault", [None, "stop", "current", "corrupt", "partial"])
def test_monitored_quiet_never_creates_points_or_starts_after_failure(
    monkeypatch, tmp_path, method, fault
):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    row = row_for(method, "1" if fault == "stop" else "0.11")
    binding = (Replay if method == "it" else peer)(row, None)
    wire = binding.wire
    wire.quiet_fault = fault
    api = Api(sample_binding=binding)
    try:
        plan = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        assert wire.at == 0
        call(
            api,
            "instrumentPlanStart",
            dict(token=plan["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        run = api._session
        if fault == "stop":
            assert wire.ready.wait(6)
            run.request_stop()
        run.thread.join(7)
        assert not run.thread.is_alive() and run.trace["closed"]
        phase = run.trace["quiet"]
        assert run.trace["exit_sequence"] == ("pending" if fault == "partial" else "sent")
        assert run.state == (
            "complete" if fault is None else "stopped" if fault == "stop" else "error"
        ), run.error
        if fault is not None:
            assert run.count == 0 and wire.index == 0 and not wire.started
            assert phase["state"] == ("cancelled" if fault == "stop" else "error")
            assert list(tmp_path.rglob("*.sample-usb.json"))
            if fault == "partial":
                assert phase["partial_hex"] == "01"
            else:
                assert wire.at == len(wire.events)
            return
        assert wire.at == len(wire.events) and wire.started
        assert phase["elapsed_s"] >= 0.11 and phase["count"] >= 1
        items, settings, state = sessions.load(run.path)
        name, (_, x, _, _) = items[0]
        assert state == "complete" and settings["conditionsFrom"] == row
        assert len(x) == plan["program"]["points"] and wire.index == len(x) * run.words
        assert name.metadata["样品采集核查"]["quiet"] == phase
        assert name.metadata["静置时间 / s"] == 0.11
        if method == "it":
            assert x[0] == 0.1 and x[-1] == pytest.approx(1.2)
    finally:
        api._shutdown()


def test_hold_uses_only_coarse_dac_word_and_respects_independent_limits(monkeypatch, tmp_path):
    row = row_for("it", "0.2")
    row["fields"]["ei"] = "4.30007"
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    binding = Replay(row, None)
    base_review = binding.review
    binding.review = lambda row, program: dict(
        base_review(row, program), minPotentialV=4.00006, maxPotentialV=4.5
    )
    api = Api(sample_binding=binding)
    try:
        plan = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        call(
            api,
            "instrumentPlanStart",
            dict(token=plan["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        run = api._session
        run.thread.join(7)
        assert run.trace["closed"] and not binding.wire.started
        assert "静置数字电位" in run.error
        assert run.trace["quiet_setpoint_V"] < 4.00006 < run.trace["digital_setpoint_V"]
        assert not run.path.exists()
    finally:
        api._shutdown()
