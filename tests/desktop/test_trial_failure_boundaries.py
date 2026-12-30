"""Fail-closed sequencing with real synthetic VLRX records; no device access."""

import json
import sqlite3

import pytest

from tests.desktop import test_trial_batch as existing
from voltlab.desktop.controllers import trial_batch, trials
from voltlab.workflow import sessions, worklist

api = existing.api


def _first(api, *methods):
    group = existing.review(api, *methods)
    key = existing.begin(api, group)
    reply = api._dispatch("trialNext", dict(key, seconds=0))
    api._session.thread.join(8)
    assert not api._session.thread.is_alive()
    return key, reply


def _no_next(api, key, before, tmp_path):
    with pytest.raises(ValueError):
        api._dispatch("trialNext", dict(key, seconds=0))
    assert {p.name for p in tmp_path.glob("*.vlt")} == before


def test_failed_sequence_commit_does_not_advance(api, tmp_path, monkeypatch):
    key, _ = _first(api, "lsv", "it")
    result = api._dispatch("poll", {})
    assert result["state"] == "complete"
    before = {p.name for p in tmp_path.glob("*.vlt")}
    real_save = worklist.save
    with monkeypatch.context() as m:
        m.setattr(worklist, "save", lambda group: (_ for _ in ()).throw(OSError("index disk failure")))
        with pytest.raises(OSError, match="index disk failure"):
            api._dispatch("batchFinish", key)
    assert worklist.save is real_save
    _no_next(api, key, before, tmp_path)
    # Explicit review may recover a genuinely complete first raw record,
    # but advances only under a newly confirmed group.
    recovered = existing.review(api, parent=key["key"])
    assert [s["state"] for s in recovered["steps"]] == ["complete", "pending"]
    new_key = existing.begin(api, recovered)
    result, state = existing.run(api, new_key)
    assert result["index"] == 1 and state["state"] == "complete"


def test_complete_state_with_conflicting_metadata_does_not_advance(api, tmp_path):
    key, reply = _first(api, "lsv", "it")
    assert api._dispatch("poll", {})["state"] == "complete"
    path = tmp_path / reply["record"]
    with sqlite3.connect(path) as db:
        meta = json.loads(db.execute("select meta from run").fetchone()[0])
        meta[0][6]["有效点数"] = 1
        db.execute("update run set meta=?", (sessions.encode(meta),))
    assert sessions.describe(path)["integrity"]["metadata"] == "conflict"
    before = {p.name for p in tmp_path.glob("*.vlt")}
    result = api._dispatch("batchFinish", key)
    assert result["state"] == "stopped" and result["done"] == 0 and result["error"]
    _no_next(api, key, before, tmp_path)


def test_raw_write_failure_preserves_prefix_and_stops_queue(api, tmp_path, monkeypatch):
    group = existing.review(api, "lsv", "it")
    key = existing.begin(api, group)
    write = sessions.Recorder.write

    def fail_final(self, blocks, revisions=(), state=None, *, meta=None):
        if state == "complete":
            raise OSError("raw final commit lost")
        return write(self, blocks, revisions, state, meta=meta)

    monkeypatch.setattr(sessions.Recorder, "write", fail_final)
    reply = api._dispatch("trialNext", dict(key, seconds=1.5))
    api._session.thread.join(8)
    assert not api._session.thread.is_alive()
    poll = api._dispatch("poll", {})
    assert poll["state"] == "error" and "raw final commit lost" in poll["error"]
    raw = tmp_path / reply["record"]
    assert raw.is_file()
    before = raw.read_bytes()
    result = api._dispatch("batchFinish", key)
    assert result["state"] == "stopped" and result["done"] == 0
    assert "raw final commit lost" in result["error"]
    assert sessions.describe(raw)["state"] == "incomplete"
    _no_next(api, key, {raw.name}, tmp_path)
    assert raw.read_bytes() == before


def test_simulated_voltage_limit_stops_before_next_item(api, tmp_path, monkeypatch):
    group = existing.review(api, "istep", "it")
    key = existing.begin(api, group)
    original_source = trial_batch._source

    def trip_source(row):
        if row["tech"] == "istep":
            return trials.create("driveLimit", row)
        return original_source(row)

    monkeypatch.setattr(trial_batch, "_source", trip_source)
    first = api._dispatch("trialNext", dict(key, seconds=0))
    api._session.thread.join(8)
    assert not api._session.thread.is_alive()
    poll = api._dispatch("poll", {})
    assert poll["state"] == "stopped" and poll["points"] == 66
    assert "越过上限" in poll["capture"]["issue"]
    verdict = api._dispatch("batchFinish", key)
    assert verdict["state"] == "stopped" and verdict["done"] == 0
    # Frontend need not supply a stop flag to prevent unsafe continuation.
    assert "越过上限" in verdict["error"]
    _no_next(api, key, {first["record"]}, tmp_path)
    stored = worklist.load(key["key"])
    assert stored["steps"][0]["state"] == "stopped"
    assert stored["steps"][1]["state"] == "pending"
    assert "越过上限" in stored["steps"][0]["error"]


def test_recovery_discards_lifecycle_complete_claim_if_manifest_conflicts(api, tmp_path):
    key, reply = _first(api, "lsv", "it")
    assert api._dispatch("poll", {})["state"] == "complete"
    raw = tmp_path / reply["record"]
    with sqlite3.connect(raw) as db:
        meta = json.loads(db.execute("select meta from run").fetchone()[0])
        meta[0][6]["有效点数"] = 1
        db.execute("update run set meta=?", (sessions.encode(meta),))
    # The index still says recording, as on a crash between raw and index commits.
    group = worklist.load(key["key"])
    assert group["state"] != "complete" and group["steps"][0]["state"] == "error"
    assert group["steps"][1]["state"] == "pending"


def test_running_queue_owns_session_between_rows_and_during_manual_wait(api, tmp_path, monkeypatch):
    from tests.experiments.test_station import setup_row
    from voltlab.desktop import app

    row = setup_row("it")
    row["waitBefore"] = "confirm dummy setup"
    group = api._dispatch("trialReview", dict(rows=[row], title="ownership test"))
    key = existing.begin(api, group)
    assert "waiting" in api._dispatch("trialNext", dict(key, seconds=0))

    # Any accidental invocation must fail at the route boundary, before
    # constructing, opening or even enumerating an instrument.
    reached = []

    def fake_route(*args):
        reached.append(args[1])

    from voltlab.desktop.controllers import capture

    routes = capture.DEVICE_COMMANDS | {"instrumentInfo", "ports", "captureStart", "begin", "watch"}
    for route in routes:
        monkeypatch.setitem(app.COMMANDS, route, fake_route)
        with pytest.raises(ValueError, match="结束当前序列"):
            api._dispatch(route, {})
    assert not reached and api._session is None and not list(tmp_path.glob("*.vlt"))
    assert api._dispatch("batchStop", key)["state"] == "stopped"
    api._dispatch("instrumentStart", {})
    assert reached == ["instrumentStart"]


def test_unconfirmed_device_record_cannot_satisfy_a_synthetic_queue_step(api, tmp_path):
    key, reply = _first(api, "lsv", "it")
    assert api._dispatch("poll", {})["state"] == "complete"
    raw = tmp_path / reply["record"]
    # Use actual VLRX record bytes but alter only the test manifest to emulate
    # a persisted device result with no confirmed exit; no instrument access.
    with sqlite3.connect(raw) as db:
        meta = json.loads(db.execute("select meta from run").fetchone()[0])
        meta[0][6].update({"退出序列": "未确认", "端口关闭": False})
        db.execute("update run set source=?,meta=?", ("instrument", sessions.encode(meta)))
    status = sessions.describe(raw)
    assert status["state"] == "complete"
    assert status["integrity"]["device"] == {"exit": "unconfirmed", "port": "unconfirmed"}
    verdict = api._dispatch("batchFinish", key)
    assert verdict["state"] == "stopped" and verdict["done"] == 0 and verdict["error"]
    _no_next(api, key, {raw.name}, tmp_path)


@pytest.mark.parametrize(
    "threshold,classification", [("0.000000001", "reached"), ("100000", "not_reached")]
)
def test_coulomb_cutoff_review_does_not_claim_device_stopped(api, threshold, classification):
    from tests.experiments.test_station import setup_row

    row = setup_row("it")
    row["fields"]["charge"] = threshold
    group = api._dispatch("trialReview", dict(rows=[row], title="charge review"))
    key = existing.begin(api, group)
    _, result = existing.run(api, key)
    assert result["state"] == "complete"
    check = worklist.load(key["key"])["steps"][0]["check"]
    assert check["status"] == classification
    assert check["unit"] == "C" and check["hardwareStopConfirmed"] is False
    assert "不代表仪器已自动停止" in check["text"]
