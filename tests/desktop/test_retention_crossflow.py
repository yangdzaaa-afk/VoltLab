"""Integrated safety replay across the retention/analysis/history bridge."""

from tests.desktop import test_retention
from tests.desktop.test_capture import setup_file, wait
from tests.desktop.test_retention import call, normal_destroy, temp_run
from voltlab.desktop import dialogs
from voltlab.workflow import sessions

desktop = test_retention.desktop
host_fixture = test_retention.host_fixture


def test_bare_history_restore_keeps_other_window_reference(desktop):
    host, _ = desktop
    a, b = host.create(), host.create()
    call(a, "setRecordRetention", {"autoKeep": False})
    run = temp_run(a)
    offer = call(a, "temporaryRecords")
    assert len(offer["records"]) == 1
    before = run.path.read_bytes()
    # Old bridge clients and current restore command support a plain name.
    # Do not call recordings first, so no incidental token protects it.
    call(b, "restore", run.path.name)
    assert b._items
    assert not a.call("closeDiscardTemporary", {"nonce": offer["nonce"], "confirmed": True})["ok"]
    assert run.path.read_bytes() == before
    assert not call(a, "temporaryRecords")["records"]
    b._window.events.closed.fire()
    info = call(a, "temporaryRecords")
    assert len(info["records"]) == 1
    normal_destroy(a)
    call(a, "closeDiscardTemporary", {"nonce": info["nonce"], "confirmed": True})
    assert not run.path.exists()


def test_snapshot_pin_draft_archive_and_restart(desktop, tmp_path, monkeypatch):
    host, home = desktop
    a, b = host.create(), host.create()
    call(a, "setRecordRetention", {"autoKeep": False})
    source, rest, started = setup_file(a, tmp_path, monkeypatch, 65)
    wait(a, lambda s: s["points"] == 28 and s["capture"]["waiting"])
    raw = a._session.path
    opts = started["options"]
    call(a, "pause", True)
    call(a, "configureLive", {"o": dict(opts, recipe=[dict(op="multiply", value=3)])})
    saved = call(a, "pin", {"note": "x3"})
    wait(a, lambda s: s["saved"] == saved)
    call(a, "configureLive", {"o": dict(opts, recipe=[dict(op="multiply", value=9)])})
    stage = home / "阶段快照.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: stage)
    assert call(a, "snapshotLive", {"record": raw.name})["counts"] == [28]
    assert not sessions.load(stage)[1].get("recipe")
    assert not sessions.describe(stage).get("temporaryRecovery")
    assert sessions.load(raw)[1]["recipe"][0]["value"] == 3
    assert not call(a, "temporaryRecords")["records"]
    with source.open("ab") as fp:
        fp.write(rest)
    call(a, "pause", False)
    end = wait(a, lambda s: s["state"] == "complete")
    assert end["draft"] and end["library"]["options"]["recipe"][0]["value"] == 9
    ref = next(r for r in call(b, "recordings") if r["file"] == raw.name)
    # Cancelling and colliding destination do not relocate.
    raw_bytes, stage_bytes = raw.read_bytes(), stage.read_bytes()
    monkeypatch.setattr(dialogs, "select_destination", lambda _: None)
    assert call(a, "archiveRecord", {"file": raw.name}) is None
    monkeypatch.setattr(dialogs, "select_destination", lambda _: stage)
    assert not a.call("archiveRecord", {"file": raw.name})["ok"]
    assert raw.read_bytes() == raw_bytes and stage.read_bytes() == stage_bytes
    destination = tmp_path / "终态.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: destination)
    assert call(a, "archiveRecord", {"file": raw.name})["moved"]
    assert not raw.exists() and destination.exists() and stage.read_bytes() == stage_bytes
    data, options, status = sessions.load(destination)
    assert len(data[0][1][1]) == 1000 and status == "complete"
    assert options["recipe"][0]["value"] == 3
    assert sessions.load(destination, saved, True)[1] == options
    assert len(sessions.timeline(destination)) == 2
    call(b, "restore", {k: ref[k] for k in ("file", "opened")})
    # Native close has no discard authorization and does not touch saved assets.
    a._window.events.closed.fire()
    b._window.events.closed.fire()
    reopened = host.create()
    assert not call(reopened, "temporaryRecords")["records"]
    _, restored, state = call(reopened, "restore", raw.name)
    assert state == "complete" and restored["recipe"][0]["value"] == 3
    assert destination.exists() and stage.read_bytes() == stage_bytes
