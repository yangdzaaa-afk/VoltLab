"""An interrupted transaction must not hide earlier committed VLT samples."""

import hashlib
import sqlite3
import subprocess
import sys
from contextlib import closing

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.desktop.app import Api
from voltlab.desktop.controllers.record_directory import identity
from voltlab.workflow import sessions
from voltlab.workflow.storage.channels import describe_items, encode

# The child owns only a synthetic file under tmp_path. A small SQLite page
# cache makes the unfinished second write spill to disk, leaving a hot
# rollback journal as an abrupt process/power failure can do.
_INTERRUPTED = """
import os
import sys
from pathlib import Path

import numpy as np

from voltlab.data import TraceName
from voltlab.workflow.sessions import Recorder
from voltlab.workflow.storage.channels import describe_items, encode, write_chunks

x = np.arange(100_000, dtype=float)
y = np.full(len(x), 0.01)
name = TraceName("synthetic long i-t")
name.technique = "i-t"
items = [(name, ("t", x, y, None))]
meta = describe_items(items)
rec = Recorder(Path(sys.argv[1]), meta, encode({"mode": "raw"}), "replay")
rec.write([(0, 0, np.column_stack((x[:30_000], y[:30_000])))])
rec.db.execute("pragma cache_size=10")
rec.db.execute("begin immediate")
write_chunks(rec.db, meta, rec.counts, [(0, 30_000, np.column_stack((x[30_000:], y[30_000:])))])
os._exit(77)
"""


def _digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_abrupt_write_recovers_committed_prefix_without_touching_source(tmp_path, monkeypatch):
    path = tmp_path / "interrupted.vlt"
    journal = tmp_path / "interrupted.vlt-journal"
    child = subprocess.run([sys.executable, "-c", _INTERRUPTED, str(path)], timeout=30)
    assert child.returncode == 77
    assert journal.is_file() and journal.stat().st_size > 512
    before = _digest(path), _digest(journal)

    # Confirm the reproduction is a hot journal, not merely an incomplete
    # but normally readable file. All platforms must not mutate the source.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
        with pytest.raises(sqlite3.OperationalError) as caught:
            conn.execute("select state from run").fetchone()
    assert caught.value.sqlite_errorcode == sqlite3.SQLITE_READONLY_ROLLBACK

    items, settings, state = sessions.load(path)
    assert state == "incomplete" and settings["mode"] == "raw"
    np.testing.assert_array_equal(items[0][1][1], np.arange(30_000))
    np.testing.assert_array_equal(items[0][1][2], np.full(30_000, 0.01))
    assert items[0][0].metadata["已记录点数"] == 30_000
    assert items[0][0].metadata["计划点数"] == 100_000
    assert sessions.describe(path)["state"] == "incomplete"
    assert sessions.timeline(path)[0]["seq"] == 0

    # Reach the same data through the actual desktop history API, without
    # launching a GUI or opening an instrument.
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    try:
        rows = api.call("recordings", {})
        assert rows["ok"] and rows["value"][0]["state"] == "incomplete"
        restored = api.call("restore", {"file": path.name})
        assert restored["ok"], restored
        (library, ids), _, actual_state = restored["value"]
        assert actual_state == "incomplete" and library[ids[0]][2] == 30_000
    finally:
        api._shutdown()

    copy = tmp_path / "recovered.vlt"
    info = sessions.copy_record(path, copy)
    assert info["state"] == "incomplete"
    saved, _, saved_state = sessions.load(copy)
    assert saved_state == "incomplete"
    np.testing.assert_array_equal(saved[0][1][1], items[0][1][1])
    np.testing.assert_array_equal(saved[0][1][2], items[0][1][2])
    assert not (tmp_path / "recovered.vlt-journal").exists()
    assert (_digest(path), _digest(journal)) == before


def test_failed_transaction_does_not_discard_previous_commit(tmp_path):
    path = tmp_path / "write-failure.vlt"
    x = np.arange(12, dtype=float)
    y = x * 0.001
    name = TraceName("synthetic i-t")
    name.technique = "i-t"
    items = [(name, ("t", x, y, None))]
    rec = sessions.Recorder(path, describe_items(items), encode({"mode": "raw"}), "replay")
    try:
        rec.write([(0, 0, np.column_stack((x[:4], y[:4])))])
        # A failure after writing the first block of a batch must roll back
        # that batch, not turn the file into an apparently complete record.
        with pytest.raises(ValueError, match="记录块顺序"):
            rec.write(
                [
                    (0, 4, np.column_stack((x[4:8], y[4:8]))),
                    (0, 9, np.column_stack((x[9:], y[9:]))),
                ],
                state="complete",
            )
        assert rec.counts == [4]
    finally:
        rec.close()
    recovered, _, state = sessions.load(path)
    assert state == "incomplete"
    np.testing.assert_array_equal(recovered[0][1][1], x[:4])
    np.testing.assert_array_equal(recovered[0][1][2], y[:4])


def test_rollback_journal_change_invalidates_record_identity(tmp_path):
    path = tmp_path / "record.vlt"
    path.write_bytes(b"record")
    before = identity(path)
    journal = tmp_path / "record.vlt-journal"
    journal.write_bytes(b"one")
    active = identity(path)
    assert active != before
    journal.write_bytes(b"longer")
    assert identity(path) != active
