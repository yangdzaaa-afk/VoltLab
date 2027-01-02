"""A legacy sequence never authorizes a new measurement by being browsed."""

import json
import sqlite3
from contextlib import closing
from time import monotonic, sleep

import pytest

from tests.desktop import sample_psa_peer, sample_steps_peer
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_route import design
from tests.desktop.test_sample_scan import scan
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.workflow import worklist


def _measure(api, sample, row, stop=False):
    calls, rows = sample
    rows[:] = [row, design()]
    g = ok(api, "deviceQueueReview", dict(title="history", samples=rows))
    permit = confirmed(api, g)
    started = next_(api, permit)
    if stop:
        until = monotonic() + 5
        while not calls and monotonic() < until:
            sleep(0.01)
        assert calls and calls[0].ready.wait(5)
        api._session.request_stop()
    _, end = finished(api, permit, started, stop=True)
    assert end["state"] == "stopped" and not end["error"] and len(calls) == 1
    path = worklist.location(g["key"])
    return path, json.loads(path.read_text("utf-8")), api._session.path


def _check_read_only(api, sample, path, record, receipt, *, can_open=True):
    before = path.read_bytes(), record.read_bytes()
    key = path.stem
    history = ok(api, "batchHistory")
    assert history[0]["source"] == "sample" and history[0]["done"] == 0
    group = ok(api, "batchDetails", dict(key=key))
    step = group["steps"][0]
    assert group["source"] == "sample" and group["recoveryBlocked"]
    assert step["state"] == "error" and step["receipt"] == receipt and step["reviewIssue"]
    assert step["canOpen"] == can_open
    if can_open:
        assert ok(api, "restore", dict(file=step["file"], sequenceKey=key, sequenceIndex=0))
    assert not api.call("batchResume", dict(key=key))["ok"]
    assert not api.call("deviceQueueReview", dict(parent=key))["ok"]
    assert len(sample[0]) == 1 and (path.read_bytes(), record.read_bytes()) == before
    return group


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
@pytest.mark.parametrize(
    "method,previous,parent", [("psa", "recording", "running"), ("swv", "error", "stopped")]
)
def test_stopped_record_with_conflicting_sequence(api, sample, method, previous, parent):
    row = sample_psa_peer.experiment() if method == "psa" else sample_steps_peer.experiment("swv")
    path, original, record = _measure(api, sample, row, stop=True)
    original["state"] = parent
    original["steps"][0].update(state=previous, error="old note")
    path.write_text(json.dumps(original), "utf-8")
    group = _check_read_only(api, sample, path, record, "mismatch")
    assert group["indexState"] == parent
    step = group["steps"][0]
    assert step["indexState"] == previous and step["recordState"] == "stopped"
    assert step["error"] == "old note"


@pytest.mark.parametrize("tech", ["it", "cv", "lsv"])
def test_slots_without_request_bodies_preserve_analysis_but_block_recovery(api, sample, tech):
    row = design() if tech == "it" else scan(tech)
    path, _, record = _measure(api, sample, row)
    with closing(sqlite3.connect(record)) as db, db:
        meta = json.loads(db.execute("select meta from run").fetchone()[0])
        for command in meta[0][6]["样品采集核查"]["steps"]:
            command.pop("request_hex", None)
        db.execute("update run set meta=?", (json.dumps(meta),))
    step = _check_read_only(api, sample, path, record, "missing")["steps"][0]
    assert step["indexState"] == step["recordState"] == "complete"


def test_identity_and_reverse_mismatch_never_promote_or_restart(api, sample):
    path, original, record = _measure(api, sample, design())
    first = original["steps"][0]
    assert first["state"] == "complete"
    first["state"] = "stopped"
    path.write_text(json.dumps(original), "utf-8")
    step = _check_read_only(api, sample, path, record, "mismatch")["steps"][0]
    assert step["indexState"] == "stopped" and step["recordState"] == "complete"
    first["state"] = "complete"
    first["frozen"]["row"]["name"] = "unrelated"
    path.write_text(json.dumps(original), "utf-8")
    _check_read_only(api, sample, path, record, "invalid", can_open=False)
    # A stale button must not open a different file after the list was painted.
    selected = dict(file=record.name, sequenceKey=path.stem, sequenceIndex=0)
    assert not api.call("restore", selected)["ok"]
    assert not api.call("restore", dict(selected, sequenceIndex=-1))["ok"]
    assert not api.call("restore", dict(selected, revision=1))["ok"]


def test_interrupted_prefix_requires_fresh_review_and_keeps_all_originals(api, sample):
    path, original, record = _measure(api, sample, design())
    original["state"] = "running"
    original["steps"][0]["state"] = "recording"
    path.write_text(json.dumps(original), "utf-8")
    with closing(sqlite3.connect(record)) as db, db:
        db.execute("update run set state='incomplete'")
    before = path.read_bytes(), record.read_bytes()
    review = ok(api, "batchDetails", dict(key=path.stem))
    step = review["steps"][0]
    assert not review["recoveryBlocked"] and step["receipt"] == "incomplete"
    assert step["canOpen"] and step["state"] == "incomplete"
    group = ok(api, "deviceQueueReview", dict(parent=path.stem))
    assert [s["state"] for s in group["steps"]] == ["pending", "pending"]
    approval = dict(
        key=group["key"], port=group["port"], firstScope="sample", confirmed=True, recoveryConfirmed=False
    )
    assert not api.call("deviceQueueConfirm", approval)["ok"]
    assert len(sample[0]) == 1 and (path.read_bytes(), record.read_bytes()) == before


@pytest.mark.parametrize(
    ("flags", "step", "expected"),
    [
        (dict(trial=True), dict(plan={"name": "source"}), "trial"),
        (dict(deviceQueue=True), dict(scope="internal-resistor-only"), "bench"),
        ({}, dict(plan={"name": "source"}), "paired"),
        ({}, {}, "analysis"),
    ],
)
def test_queue_source_uses_saved_structure_not_title(flags, step, expected):
    assert worklist._source(dict(title="sample", steps=[step], **flags)) == expected


def test_verified_steps_can_be_reused_without_copying_review_flags(api, sample):
    path, _, record = _measure(api, sample, design())
    before = path.read_bytes(), record.read_bytes()
    review = ok(api, "batchDetails", dict(key=path.stem))
    assert not review["recoveryBlocked"] and review["steps"][0]["receipt"] == "verified"
    group = ok(api, "deviceQueueReview", dict(parent=path.stem))
    assert [s["state"] for s in group["steps"]] == ["complete", "pending"]
    p = confirmed(api, group)
    assert p["index"] == 1
    ok(api, "deviceQueueStop", dict(p, record=None))
    successor = worklist.location(group["key"]).read_text("utf-8")
    assert '"_history"' not in successor and '"recoveryBlocked"' not in successor
    assert len(sample[0]) == 1 and (path.read_bytes(), record.read_bytes()) == before
