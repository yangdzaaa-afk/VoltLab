import json
import sqlite3
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.workflow import sessions
from voltlab.workflow.storage import archive
from voltlab.workflow.storage.channels import describe_items, encode, iter_blocks

NAME = "20261230-121314-1234abcdef.vlt"


def _create(path, *, source="capture", state="complete"):
    x = np.arange(12, dtype=float)
    name = TraceName("原始电流")
    name.technique = "i-t"
    name.metadata = {"单位": "A", "样品": "synthetic"}
    name.source = {"辅助数据": x * 5}
    items = [(name, ("t", x, -x * 0.001, None))]
    start = encode({"mode": "raw", "sample": "archive-test"})
    recorder = sessions.Recorder(path, describe_items(items), start, source)
    try:
        n = 12 if state == "complete" else 6
        revision = sessions.revision_row(1, [n], start, "保留标记")
        recorder.write(iter_blocks(items, [0], [n]), [revision], state=state)
    finally:
        recorder.close()
    return n


@pytest.fixture
def roots(tmp_path, monkeypatch):
    home, saved = tmp_path / "Sessions", tmp_path / "Results"
    home.mkdir()
    saved.mkdir()
    monkeypatch.setattr(sessions, "home", lambda: home)
    return home, saved


@pytest.mark.parametrize("state", ["complete", "stopped"])
@pytest.mark.parametrize("source", ["capture", "instrument"])
def test_managed_save_as_keeps_every_sample_history_and_identity(roots, source, state):
    home, saved = roots
    path, dest = home / NAME, saved / "实验结果.vlt"
    n = _create(path, source=source, state=state)
    original, settings, _ = sessions.load(path)
    timeline = sessions.timeline(path)
    result = archive.save_as(path, dest, home)
    assert result["moved"] is True and result["retained"] is None
    assert result["path"] == str(dest) and not path.exists()
    assert archive.saved_path(home, path.name) == dest
    assert list(archive.saved_locations(home)) == [(NAME, dest)]
    restored, new_settings, new_state = sessions.load(dest)
    assert new_state == state and new_settings == settings and len(restored[0][1][1]) == n
    np.testing.assert_array_equal(restored[0][1][1], original[0][1][1])
    np.testing.assert_array_equal(restored[0][1][2], original[0][1][2])
    np.testing.assert_array_equal(restored[0][0].source["辅助数据"], original[0][0].source["辅助数据"])
    assert sessions.timeline(dest) == timeline
    assert not list(home.glob("*.vlt")) and not list(home.glob(".voltlab-*"))
    assert list(saved.iterdir()) == [dest]


@pytest.mark.parametrize("kind", ["external", "legacy", "analysis", "incomplete", "imported", "stage"])
def test_external_legacy_analysis_or_incomplete_is_never_moved(roots, kind):
    home, saved = roots
    path = (saved if kind == "external" else home) / ("WE1-import.vlt" if kind == "imported" else NAME)
    _create(
        path,
        source="analysis" if kind == "analysis" else "capture",
        state=None if kind == "incomplete" else "complete",
    )
    if kind in ("legacy", "stage"):
        with closing(sqlite3.connect(path)) as db, db:
            if kind == "legacy":
                db.execute("drop table archive_identity")
            else:
                meta = json.loads(db.execute("select meta from run").fetchone()[0])
                meta[0][6]["阶段快照"] = True
                db.execute("update run set meta=?", (encode(meta),))
    before = path.read_bytes()
    dest = saved / "copy.vlt"
    result = archive.save_as(path, dest, home)
    assert not result["moved"] and result["retained"] == str(path)
    assert path.read_bytes() == before and dest.exists()
    assert not list(archive.saved_locations(home))


def test_cancellation_collision_and_foreign_sidecars_preserve_source(roots):
    home, saved = roots
    path = home / NAME
    _create(path)
    before = path.read_bytes()
    assert archive.save_as(path, None, home) is None
    dest = saved / "exists.vlt"
    dest.write_bytes(b"existing")
    with pytest.raises(FileExistsError):
        archive.save_as(path, dest, home)
    assert dest.read_bytes() == b"existing"
    side = saved / "other.vlt-wal"
    side.write_bytes(b"foreign")
    with pytest.raises(FileExistsError):
        archive.save_as(path, saved / "other.vlt", home)
    assert side.read_bytes() == b"foreign"
    assert path.read_bytes() == before
    assert not (home / ".saved").exists()


def test_source_changed_after_copy_preserves_both_valid_snapshots(roots, monkeypatch):
    home, saved = roots
    path, dest = home / NAME, saved / "copy.vlt"
    _create(path)
    copy = sessions.copy_record

    def changed(source, output):
        info = copy(source, output)
        with closing(sqlite3.connect(source)) as db, db:
            db.execute("update revisions set note=? where seq=1", ("changed",))
        return info

    monkeypatch.setattr(sessions, "copy_record", changed)
    result = archive.save_as(path, dest, home)
    assert not result["moved"] and path.exists() and dest.exists()
    assert sessions.timeline(path)[0]["note"] == "changed"
    assert sessions.timeline(dest)[0]["note"] == "保留标记"
    assert not list(archive.saved_locations(home))


def test_destination_valid_but_changed_cannot_retire_original(roots, monkeypatch):
    home, saved = roots
    path, dest = home / NAME, saved / "copy.vlt"
    _create(path)
    before = path.read_bytes()
    copy = sessions.copy_record

    def changed(source, output):
        info = copy(source, output)
        with closing(sqlite3.connect(output)) as db, db:
            db.execute("update revisions set note=? where seq=1", ("changed",))
        return info

    monkeypatch.setattr(sessions, "copy_record", changed)
    with pytest.raises(ValueError, match="数据不一致"):
        archive.save_as(path, dest, home)
    assert path.read_bytes() == before and dest.exists()
    assert not list(archive.saved_locations(home))


def test_failed_retirement_restores_source_and_keeps_verified_copy(roots, monkeypatch):
    home, saved = roots
    path, dest = home / NAME, saved / "copy.vlt"
    _create(path)
    before = path.read_bytes()
    unlink = Path.unlink

    def blocked(self, *args, **kwargs):
        if self.name == NAME and self.parent.name.startswith(".voltlab-retire-"):
            # Windows sharing violation or an equivalent file removal failure.
            raise PermissionError("locked")
        return unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", blocked)
    result = archive.save_as(path, dest, home)
    assert not result["moved"] and dest.exists()
    assert path.read_bytes() == before and "locked" in result["reason"]
    assert not list(archive.saved_locations(home))
    if result["retained"] != str(path):
        assert Path(result["retained"]).read_bytes() == before


def test_receipt_never_follows_replaced_or_invalid_destination(roots):
    home, saved = roots
    path, dest = home / NAME, saved / "copy.vlt"
    _create(path)
    assert archive.save_as(path, dest, home)["moved"]
    dest.unlink()
    _create(dest)
    assert archive.saved_path(home, NAME) is None
    dest.write_bytes(b"not a VLT")
    assert archive.saved_path(home, NAME) is None
    assert not list(archive.saved_locations(home))


def test_real_offline_stream_path_preserves_all_channels_and_selected_channel(roots):
    from voltlab.acquisition.rx_capture import pulse_demo
    from voltlab.acquisition.source import Source
    from voltlab.workflow.streaming import Stream

    home, saved = roots
    stream = Stream(Source(data=pulse_demo()), {"mode": "raw"}, channel=2)
    stream.start()
    try:
        stream.thread.join(5)
        assert not stream.thread.is_alive() and stream.state == "complete"
    finally:
        stream.close()
    old = stream.path
    before, config, _ = sessions.load(old)
    out = saved / "three-channels.vlt"
    assert archive.save_as(old, out, home)["moved"]
    after, params, state = sessions.load(out)
    assert state == "complete" and params == config and params["capture"]["channel"] == 2
    assert len(before) == len(after) == 3
    for (old_name, old_values), (new_name, new_values) in zip(before, after, strict=True):
        assert old_name.metadata == new_name.metadata
        for a, b in zip(old_values, new_values, strict=True):
            np.testing.assert_array_equal(a, b)
        for key in old_name.source:
            np.testing.assert_array_equal(old_name.source[key], new_name.source[key])


def test_marked_export_outside_managed_directory_is_not_retired(roots):
    home, saved = roots
    path = home / NAME
    _create(path)
    external = saved / NAME
    sessions.copy_record(path, external)
    before = external.read_bytes()
    result = archive.save_as(external, saved / "second.vlt", home)
    assert not result["moved"] and external.read_bytes() == before and path.exists()


def test_terminal_source_with_live_wal_can_be_copied_but_not_retired(roots):
    home, saved = roots
    path, dest = home / NAME, saved / "snapshot.vlt"
    _create(path)
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("pragma journal_mode=WAL").fetchone() == ("wal",)
        db.execute("pragma wal_autocheckpoint=0")
        with db:
            db.execute("update revisions set note=? where seq=1", ("still open",))
        assert path.with_name(path.name + "-wal").exists()
        result = archive.save_as(path, dest, home)
        assert not result["moved"] and path.exists()
        assert sessions.timeline(dest)[0]["note"] == "still open"
        assert not list(archive.saved_locations(home))


def test_replacement_in_retirement_window_is_not_deleted(roots, monkeypatch):
    home, saved = roots
    path, dest = home / NAME, saved / "copy.vlt"
    _create(path)
    original = path.read_bytes()
    relocated = home / "concurrent-preserved.vlt"
    rename = Path.rename

    def concurrent(self, target):
        if self == path and Path(target).parent.name.startswith(".voltlab-retire-"):
            rename(self, relocated)
            self.write_bytes(b"concurrent replacement")
        return rename(self, target)

    monkeypatch.setattr(Path, "rename", concurrent)
    result = archive.save_as(path, dest, home)
    assert not result["moved"] and relocated.read_bytes() == original
    assert path.read_bytes() == b"concurrent replacement"
    assert sessions.load(dest)[2] == "complete"
    assert not list(archive.saved_locations(home))
