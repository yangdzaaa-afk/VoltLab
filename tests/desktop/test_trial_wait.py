"""Manual gates in generated-only sequences: no instrument or early record creation."""

from copy import deepcopy
from pathlib import Path

import pytest

from tests.experiments.test_station import setup_row
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture, trial_batch
from voltlab.experiments.station import validate
from voltlab.workflow import sessions, worklist


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)

    def no_io(*args, **kw):
        pytest.fail("manual waiting must never use a real instrument or file dialog")

    monkeypatch.setattr(capture.station, "configured", no_io)
    monkeypatch.setattr(capture, "candidates", no_io)
    monkeypatch.setattr(capture.dialogs, "open_file", no_io)
    instance = Api()
    yield instance
    instance._shutdown()


def rows(*methods):
    return [setup_row(k) for k in methods]


def review(api, sequence=None, parent=None):
    p = dict(title="synthetic waiting proof", rows=sequence, parent=parent)
    return api._dispatch("trialReview", p)


def confirm(api, group):
    key = group["key"]
    api._dispatch("batchConfirm", dict(key=key, modes=[s["mode"] for s in group["steps"]]))
    return key


def request(api, key, ack=None):
    return api._dispatch("trialNext", dict(key=key, seconds=0, **({"waitAck": ack} if ack else {})))


def gate(api, key):
    reply = request(api, key)
    assert set(reply) == {"waiting", "index"}
    return reply["waiting"]


def ack(gate_info):
    return {k: gate_info[k] for k in ("index", "token")}


def finish(api, key):
    api._session.thread.join(8)
    assert not api._session.thread.is_alive()
    poll = api._dispatch("poll", {})
    assert poll["state"] == "complete" and not poll["error"]
    result = api._dispatch("batchFinish", {"key": key})
    assert not result["error"]
    return result


def records(tmp_path):
    return {f.name: f.read_bytes() for f in Path(tmp_path).rglob("*.vlt")}


def test_first_and_later_gate_only_start_matching_pending_step(api, tmp_path, monkeypatch):
    sequence = rows("cv", "it", "lsv")
    sequence[1]["waitBefore"] = "更换样品并核实电解液"
    checked = review(api, sequence)
    assert checked["steps"][1]["waitBefore"] == sequence[1]["waitBefore"]
    assert not records(tmp_path)
    key = confirm(api, checked)
    first = request(api, key)
    assert first["index"] == 0
    assert finish(api, key)["done"] == 1
    before = records(tmp_path)
    run = api._session

    # Before creating a new trial source, issue a gate with no VLT or worker.
    original_source = trial_batch._source
    monkeypatch.setattr(trial_batch, "_source", lambda _: pytest.fail("source created during wait"))
    with pytest.raises(ValueError, match="过期"):
        request(api, key, {"index": 1, "token": "fabricated"})
    live_gate = gate(api, key)
    assert live_gate["index"] == 1 and live_gate["key"] == key
    assert live_gate["instruction"] == sequence[1]["waitBefore"]
    assert gate(api, key) == live_gate  # polling is idempotent
    assert worklist.load(key)["waitingGate"] == live_gate
    assert api._session is run and api._batch.current is None
    assert api._batch.group["steps"][1]["state"] == "pending"
    assert "waitConfirmed" not in api._batch.group["steps"][1]
    with pytest.raises(ValueError, match="过期"):
        request(api, key, {"index": 0, "token": live_gate["token"]})
    with pytest.raises(ValueError, match="过期"):
        request(api, key, dict(index=1, token="incorrect"))
    assert records(tmp_path) == before
    # Unconfirmed ordinary next cannot bypass the guard even when repeated.
    assert gate(api, key) == live_gate and records(tmp_path) == before

    monkeypatch.setattr(trial_batch, "_source", original_source)
    second = request(api, key, ack(live_gate))
    assert second["index"] == 1 and "waiting" not in second
    assert "waitingGate" not in api._batch.group
    evidence = worklist.load(key)["steps"][1]["waitConfirmed"]
    assert evidence["key"] == key and evidence["index"] == 1
    assert evidence["instruction"] == sequence[1]["waitBefore"] and evidence["time"]
    assert "token" not in evidence
    with pytest.raises(ValueError):
        request(api, key, ack(live_gate))
    assert finish(api, key)["done"] == 2
    # Duplicate ACK cannot start an ordinary subsequent row either.
    with pytest.raises(ValueError, match="过期"):
        request(api, key, ack(live_gate))
    assert request(api, key)["index"] == 2
    assert finish(api, key)["state"] == "complete"
    assert records(tmp_path)[first["record"]] == before[first["record"]]
    assert len(records(tmp_path)) == 3


def test_stop_while_waiting_and_resume_preserve_completed_record(api, tmp_path):
    sequence = rows("cv", "it")
    sequence[1]["waitBefore"] = "检查下一项"
    key = confirm(api, review(api, sequence))
    first = request(api, key)
    assert finish(api, key)["done"] == 1
    old_gate = gate(api, key)
    before = records(tmp_path)
    stopped = api._dispatch("batchStop", {"key": key})
    assert (stopped["state"], stopped["done"]) == ("stopped", 1)
    original = worklist.location(key).read_bytes()
    saved = worklist.load(key)
    assert saved["steps"][1]["state"] == "pending" and saved["steps"][1]["file"] == ""
    assert "waitingGate" not in saved and records(tmp_path) == before
    with pytest.raises(ValueError):
        request(api, key, ack(old_gate))

    fresh = Api()
    try:
        resumed = review(fresh, parent=key)
        assert resumed["steps"][0]["state"] == "complete"
        resumed_key = confirm(fresh, resumed)
        new_gate = gate(fresh, resumed_key)
        assert new_gate["index"] == old_gate["index"]
        assert new_gate["token"] != old_gate["token"] and resumed_key != key
        with pytest.raises(ValueError):
            request(fresh, resumed_key, ack(old_gate))
        with pytest.raises(ValueError):
            request(fresh, key, ack(old_gate))
        assert records(tmp_path) == before
        assert request(fresh, resumed_key, ack(new_gate))["index"] == 1
        assert finish(fresh, resumed_key)["state"] == "complete"
        current = worklist.load(resumed_key)
        assert current["steps"][0]["file"] == first["record"]
        assert worklist.location(key).read_bytes() == original
        assert records(tmp_path)[first["record"]] == before[first["record"]]
    finally:
        fresh._shutdown()


def test_restart_during_first_gate_never_reuses_ack_or_runs_automatically(api, tmp_path):
    sequence = rows("it")
    sequence[0]["waitBefore"] = "准备条件"
    key = confirm(api, review(api, sequence))
    old = gate(api, key)
    assert api._session is None and not records(tmp_path)
    # Wire state survives, but load treats an abandoned active group as
    # incomplete. Explicitly starting a new resume creates a new gate.
    original = worklist.location(key).read_bytes()
    api._shutdown()
    assert worklist.load(key)["state"] == "incomplete"
    fresh = Api()
    try:
        resumed = review(fresh, parent=key)
        new_key = confirm(fresh, resumed)
        new = gate(fresh, new_key)
        assert new["token"] != old["token"]
        with pytest.raises(ValueError):
            request(fresh, new_key, ack(old))
        assert not records(tmp_path)
        assert request(fresh, new_key, ack(new))["index"] == 0
        assert finish(fresh, new_key)["state"] == "complete"
        assert worklist.location(key).read_bytes() == original
    finally:
        fresh._shutdown()


@pytest.mark.parametrize("instruction", [True, 123, "x" * 161, "swap\nsample"])
def test_invalid_wait_instruction_rejected_in_queue_and_preflight(api, tmp_path, instruction):
    row = setup_row("it")
    row["waitBefore"] = instruction
    with pytest.raises(ValueError, match="人工等待"):
        validate([row])
    checked = review(api, [row])
    assert checked["errors"][0]["index"] == 0 and "人工等待" in checked["errors"][0]["message"]
    assert api._session is None and not list(tmp_path.iterdir())


def test_gate_issue_and_ack_save_failures_do_not_start_trial(api, tmp_path, monkeypatch):
    sequence = rows("it")
    sequence[0]["waitBefore"] = "确认"
    key = confirm(api, review(api, sequence))
    original_save = worklist.save

    def fail_save(_):
        raise OSError("synthetic disk failure")

    monkeypatch.setattr(worklist, "save", fail_save)
    with pytest.raises(OSError):
        gate(api, key)
    assert "waitingGate" not in api._batch.group
    assert api._session is None and not records(tmp_path)
    monkeypatch.setattr(worklist, "save", original_save)
    ready = gate(api, key)
    monkeypatch.setattr(worklist, "save", fail_save)
    with pytest.raises(OSError):
        request(api, key, ack(ready))
    assert api._batch.group["waitingGate"] == ready
    assert "waitConfirmed" not in api._batch.group["steps"][0]
    assert api._session is None and not records(tmp_path)
    monkeypatch.setattr(worklist, "save", original_save)
    assert request(api, key, ack(ready))["index"] == 0
    assert finish(api, key)["state"] == "complete"


def test_changed_step_instruction_cannot_be_confirmed_with_old_token(api, tmp_path):
    sequence = rows("it")
    sequence[0]["waitBefore"] = "第一项准备"
    key = confirm(api, review(api, sequence))
    ready = gate(api, key)
    changed = deepcopy(api._batch.group["steps"][0]["plan"])
    changed["waitBefore"] = "新指令"
    api._batch.group["steps"][0]["plan"] = changed
    with pytest.raises(ValueError, match="过期"):
        request(api, key, ack(ready))
    assert api._session is None and not records(tmp_path)
