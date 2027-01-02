"""Additional, host-only stops on simulated ordinary samples. No physical ports."""

import json
import sqlite3
from contextlib import closing
from copy import deepcopy
from time import monotonic, sleep

import pytest

from tests.desktop.sample_be_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_be import prepare
from tests.desktop.test_sample_route import Replay
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.workflow import run_control, sample_receipt, sequence_receipt, sessions, worklist


def _paused(api, sample, be=False, *, timed=False):
    if be:
        row = (
            experiment(dt="2", preTime=".65", ratio="0", charge="", beRunTime="10", beGuard="")
            if timed
            else experiment(dt=".1", preTime=".65", ratio="0", charge=".1", beGuard="4")
        )
        g, permit = prepare(api, sample, row)
    else:
        g = ok(api, "deviceQueueReview", dict(title="Cutoff", samples=sample[1]))
        permit = (
            ok(
                api,
                "deviceQueueConfirm",
                dict(
                    key=g["key"],
                    port=g["port"],
                    firstScope="sample",
                    confirmed=True,
                    recoveryConfirmed=False,
                    acceptChargeEndpoint=True,
                ),
            )
            if sample[1][0]["fields"]["charge"]
            else confirmed(api, g)
        )
    started = next_(api, permit)
    until = monotonic() + 5
    while not sample[0] and monotonic() < until:
        sleep(0.01)
    wire = sample[0][0]
    assert wire.ready.wait(4)
    return g, permit, started, wire


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
@pytest.mark.parametrize(
    ("be", "mode"), [(False, "charge"), (False, "above"), (True, "charge"), (True, "below")]
)
def test_operator_stop_reopens_only_complete_main_windows_and_stops_queue(api, sample, be, mode):
    g, permit, started, wire = _paused(api, sample, be)
    edit = dict(
        record=started["record"], revision=0, mode=mode, value=0.0002 if mode == "below" else 1e-7
    )
    try:
        assert not api.call("operatorStop", dict(edit, record="previous.vlt"))["ok"]
        assert not api.call("operatorStop", dict(edit, mode="above", value=0.003))["ok"]
        assert not api.call("operatorStop", dict(edit, mode="charge", value=0))["ok"]
        s = ok(api, "operatorStop", edit)
        assert s["revision"] == 1 and s["latest"]["after"] == 4
        assert not api.call("operatorStop", dict(edit, mode="off", value=None))["ok"]
    finally:
        wire.release.set()
    # Finish via normal polling, never rely on an extra manual stop request.
    info, result = finished(api, permit, started)
    assert result["state"] == "stopped" and not result["error"], result
    assert info["capture"]["operatorStop"]["hit"]["index"] == 5
    assert not api.call("operatorStop", dict(edit, revision=1))["ok"]
    assert len(sample[0]) == 1 and wire.at == len(wire.events)
    assert not api.call("deviceQueueAdvance", permit)["ok"]
    record = worklist.load(g["key"])
    step = record["steps"][0]
    assert step["state"] == "stopped" and record["steps"][1]["state"] == "pending"
    path = worklist.record_path(step)
    assert sessions.describe(path)["operatorStopIndex"] == 5
    items, options, state = sequence_receipt.inspect(record, step, path)
    assert state == "stopped" and options["conditionsFrom"] == sample[1][0]
    name, (_, x, y, _) = items[-1]
    assert len(x) == 5
    trace = name.metadata["样品采集核查"]
    assert trace["closed"] and trace["exit_sequence"] == "sent" and trace["stop"]["sent"] == 2
    event = name.metadata[run_control.FIELD]
    assert event["hit"] == dict(index=5, current_A=y[-1], charge_C=name.source["接收累积电量 / C"][-1])
    assert event == trace["operator_stop"] and event["edits"][0]["mode"] == mode
    bad = deepcopy(items)
    for n, _ in bad:
        n.metadata["样品采集核查"]["operator_stop"]["edits"][0]["after"] = 1
    bad[-1][0].metadata[run_control.FIELD]["edits"][0]["after"] = 1
    with pytest.raises(ValueError, match="运行中截止"):
        sample_receipt.inspect(record, step, bad, options, state, sessions.describe(path))
    # Standalone history load must validate the same stop without a queue.
    with closing(sqlite3.connect(path)) as db, db:
        rows = json.loads(db.execute("SELECT meta FROM run").fetchone()[0])
        for row in rows:
            row[6]["运行中截止点"] = 4
        db.execute("UPDATE run SET meta=?", (json.dumps(rows),))
    with pytest.raises(ValueError, match="运行中截止"):
        sessions.load(path)


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
def test_planned_charge_and_operator_stop_same_window_preserve_both_and_block_next(api, sample):
    sample[1][0]["fields"]["charge"] = "0.000006"
    g, permit, started, wire = _paused(api, sample)
    try:
        ok(api, "operatorStop", dict(record=started["record"], revision=0, mode="above", value=1e-7))
    finally:
        wire.release.set()
    info, result = finished(api, permit, started)
    assert result["state"] == "stopped" and not result["error"], (result, info["state"])
    assert info["state"] == "complete" and info["points"] == 5
    step = worklist.load(g["key"])["steps"][0]
    items, _, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    meta = items[0][0].metadata
    assert state == "complete" and meta["截止原因"] == ["charge"] and meta["运行中截止点"] == 5
    assert not api.call("deviceQueueAdvance", permit)["ok"] and len(sample[0]) == 1


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
def test_edit_clear_do_not_disable_planned_charge_or_rewrite_initial_plan(api, sample):
    sample[1][0]["fields"]["charge"] = "0.000012"
    g, permit, started, wire = _paused(api, sample)
    try:
        for i, (mode, value) in enumerate([("charge", 1.0), ("above", 1e-6), ("off", None)]):
            edit = dict(record=started["record"], revision=i, mode=mode, value=value)
            ok(api, "operatorStop", edit)
    finally:
        wire.release.set()
    info, result = finished(api, permit, started)
    assert not result["error"] and info["state"] == "complete", result
    step = worklist.load(g["key"])["steps"][0]
    items, _, _ = sequence_receipt.inspect(g, step, worklist.record_path(step))
    name, (_, x, _, _) = items[0]
    assert 4 < len(x) < 12 and name.metadata["截止原因"] == ["charge"]
    event = name.metadata[run_control.FIELD]
    assert event["hit"] is None and [e["after"] for e in event["edits"]] == [4, 4, 4]
    ok(api, "deviceQueueStop", dict(permit, record=None))


@pytest.mark.parametrize("sample", ["stop_pre"], indirect=True)
def test_pre_stage_rejects_edits(api, sample):
    _, permit, started, wire = _paused(api, sample, True)
    try:
        assert not api.call(
            "operatorStop", dict(record=started["record"], revision=0, mode="charge", value=0.001)
        )["ok"]
        api._session.request_stop()
    finally:
        wire.release.set()
    _, result = finished(api, permit, started, stop=True)
    assert result["state"] == "stopped" and len(wire.began) == 1


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
@pytest.mark.parametrize("fault", ["overcurrent", "exit"])
def test_operator_stop_does_not_hide_safety_failure(api, sample, fault):
    _, permit, started, wire = _paused(api, sample)
    path = api._session.path
    try:
        ok(api, "operatorStop", dict(record=started["record"], revision=0, mode="above", value=1e-7))
        peer = Replay(sample[1][0], fault).wire
        if fault == "overcurrent":
            wire.words[4] = peer.words[4]
        else:
            wire.events[-1] = peer.events[-1]
    finally:
        wire.release.set()
    info, result = finished(api, permit, started)
    assert result["state"] == "stopped" and result["error"] and info["error"]
    assert not api.call("deviceQueueAdvance", permit)["ok"] and len(sample[0]) == 1
    items, _, state = sessions.load(path)
    assert state == "incomplete" and "operatorStopIndex" not in sessions.describe(path)
    metadata = items[0][0].metadata
    hit = metadata[run_control.FIELD]["hit"]
    trace = metadata["样品采集核查"]
    assert trace["closed"]
    if fault == "overcurrent":
        assert hit is None and info["points"] == 4 and trace["exit_sequence"] == "sent"
    else:
        assert hit["index"] == 5 and info["points"] == 5 and trace["exit_sequence"] != "sent"


def test_signed_equality_and_invalid_updates():
    for mode in ["charge", "above", "below"]:
        control = run_control.OperatorStop(0.005)
        control.change(3, 0, mode, 0.0009765625)
        assert control.reached(4, -0.0009765625, -0.0009765625)
    for mode, value in [
        ("off", 0),
        ("above", 0.005),
        ("charge", float("nan")),
        ("below", -1),
        ("above", 1e-60),
        ("below", 1e-80),
        ("charge", True),
    ]:
        with pytest.raises(ValueError):
            run_control.OperatorStop(0.005).change(2, 0, mode, value)


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
def test_be_main_time_and_live_cutoff_together_preserve_both(api, sample):
    g, permit, started, wire = _paused(api, sample, be=True, timed=True)
    try:
        status = ok(
            api, "operatorStop", dict(record=started["record"], revision=0, mode="charge", value=1e-7)
        )
        assert status["latest"]["after"] == 4
    finally:
        wire.release.set()
    info, result = finished(api, permit, started)
    assert not result["error"] and result["state"] == "stopped"
    assert info["state"] == "complete"
    step = worklist.load(g["key"])["steps"][0]
    path = worklist.record_path(step)
    items, _, state = sequence_receipt.inspect(g, step, path)
    meta = items[-1][0].metadata
    assert state == "complete" and meta["截止原因"] == ["time"]
    assert meta["运行中截止点"] == 5 and meta["截止累计时间 / s"] == 10
    assert sessions.describe(path)["operatorStopIndex"] == 5
    assert not api.call("deviceQueueAdvance", permit)["ok"] and len(sample[0]) == 1
