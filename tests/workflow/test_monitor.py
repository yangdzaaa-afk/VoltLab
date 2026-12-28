"""Folder races and interrupted saves. The tests create only synthetic BIN files."""

import os

import pytest

from tests.fixtures.chi import raw_record
from voltlab.formats import snapshot
from voltlab.workflow import monitor


def test_starting_set_and_one_delivery_after_stable_polls(tmp_path):
    a = tmp_path / "a.bin"
    a.write_bytes(raw_record())
    feed = monitor.Monitor(tmp_path)
    assert feed.poll() == ([], [])
    b = tmp_path / "b.BIN"
    raw = raw_record()
    b.write_bytes(raw[:60])
    assert feed.poll() == ([], [])
    assert feed.poll() == ([], [])
    b.write_bytes(raw)
    assert feed.poll() == ([], [])
    added, issues = feed.poll()
    assert not issues and [e.file for e in added] == [b.name]
    assert feed.poll() == ([], [])
    assert not feed.pending and not feed.failures
    assert feed.known[b.name] == snapshot.stamp(b)
    assert a.read_bytes() == raw and b.read_bytes() == raw


def test_concurrent_replacement_with_same_timestamp_and_size(tmp_path):
    f = tmp_path / "test.bin"
    a, b = raw_record(notes="a"), raw_record(notes="b")
    assert len(a) == len(b) and a != b
    f.write_bytes(a)
    old = f.stat()
    feed = monitor.Monitor(tmp_path)
    new = tmp_path / "replacement"
    new.write_bytes(b)
    os.utime(new, ns=(old.st_atime_ns, old.st_mtime_ns))
    new.replace(f)
    assert f.stat().st_mtime_ns == old.st_mtime_ns
    assert feed.poll() == ([], [])
    added, errors = feed.poll()
    assert len(added) == 1 and not errors
    assert feed.poll() == ([], [])
    f.unlink()
    assert feed.poll() == ([], []) and not feed.known
    f.write_bytes(a)
    assert feed.poll() == ([], [])
    assert len(feed.poll()[0]) == 1


def test_version_change_between_read_and_decode(monkeypatch, tmp_path):
    f = tmp_path / "race.bin"
    f.write_bytes(raw_record())
    original = snapshot.stamp
    token = original(f)
    calls = []

    def changed(path):
        calls.append(path)
        if len(calls) == 2:
            path.write_bytes(b"updated")
        return original(path)

    monkeypatch.setattr(snapshot, "stamp", changed)
    with pytest.raises(OSError, match="替换"):
        snapshot.read_bin(f, token)
    assert len(calls) == 2


def test_transient_locks_retry_and_corrupt_neighbor_reported_once(tmp_path, monkeypatch):
    feed = monitor.Monitor(tmp_path)
    good = tmp_path / "good.bin"
    bad = tmp_path / "bad.bin"
    good.write_bytes(raw_record())
    bad.write_bytes(b"bad")
    reader = monitor.read_bin
    calls = []

    def locked(path, token):
        if path == good and len(calls) < 4:
            calls.append(path)
            raise PermissionError
        return reader(path, token)

    monkeypatch.setattr(monitor, "read_bin", locked)
    messages = []
    files = []
    for _ in range(10):
        data, errors = feed.poll()
        messages.extend(errors)
        files.extend(row.file for row in data)
    assert files == ["good.bin"]
    assert sum("bad.bin" in note for note in messages) == 1
    assert sum("good.bin" in note for note in messages) == 1
    bad.write_bytes(raw_record())
    assert feed.poll() == ([], [])
    assert feed.poll()[0][0].file == "bad.bin"


def test_disconnect_and_multiple_arrivals_use_file_time(tmp_path, monkeypatch):
    feed = monitor.Monitor(tmp_path)

    def fail(folder):
        raise PermissionError

    with monkeypatch.context() as ctx:
        ctx.setattr(monitor, "scan", fail)
        with pytest.raises(ValueError, match="暂时"):
            feed.poll()
    for i, name in enumerate(["zz.bin", "a.bin"]):
        f = tmp_path / name
        f.write_bytes(raw_record())
        os.utime(f, (1_740_000_000 + i, 1_740_000_000 + i))
    assert feed.poll() == ([], [])
    assert [a.file for a in feed.poll()[0]] == ["zz.bin", "a.bin"]
    assert feed.poll() == ([], [])
