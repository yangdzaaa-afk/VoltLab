import sqlite3
import time
from contextlib import closing

import numpy as np
import pytest

from voltlab.desktop import app, dialogs
from voltlab.formats.dataio import TraceName
from voltlab.workflow import sessions


def sample(n=700):
    x = np.arange(n) * 0.01
    name = TraceName("signal")
    name.technique = "i-t"
    name.metadata = {"test": "retained"}
    name.source = {"额外列": x * 3}
    return name, ("t", x, np.cos(x) * 0.02, None)


def until(ok, seconds=4):
    stop = time.monotonic() + seconds
    while not ok():
        if time.monotonic() > stop:
            pytest.fail("writer did not advance")
        time.sleep(0.01)


def test_changes_and_marks_survive_early_stop(tmp_path):
    s = sessions.Session([sample()], {"mode": "raw"}, 5, tmp_path)
    s.start()
    try:
        until(lambda: s.counts[0] > 8)
        s.paused.set()
        time.sleep(0.16)
        n = s.counts[0]
        items, info = s.snapshot()
        assert len(items[0][0].source["额外列"]) == n
        assert info["paused"]
        cfg = {"mode": "autopeak", "recipe": [{"op": "multiply", "value": "3"}]}
        assert s.change(cfg) == 1
        assert s.change(cfg) == 1
        seq = s.change(cfg, "峰起始")
        cfg["recipe"][0]["value"] = "99"
        until(lambda: s.saved_revision == seq)
        assert s.counts[0] == n
        in_progress, _, state = sessions.load(s.path)
        assert state == "incomplete" and len(in_progress[0][1][1]) == n
        s.paused.clear()
        until(lambda: s.counts[0] > n)
        s.change({"mode": "raw"})
    finally:
        s.close()
    assert sessions.describe(s.path)["marks"] == 1
    assert sessions.describe(s.path)["changes"] == 3
    events = sessions.timeline(s.path)
    assert [e["seq"] for e in events] == [3, 2, 1, 0]
    snapshot, o, state = sessions.load(s.path, seq, True)
    assert state == "bookmark" and len(snapshot[0][1][1]) == n
    assert o["recipe"][0]["value"] == "3"
    full, o2, state = sessions.load(s.path, seq)
    assert o == o2 and state == "stopped"
    assert len(full[0][1][1]) > n
    assert full[0][0].metadata["test"] == "retained"
    with pytest.raises(ValueError):
        s.change({})
    with pytest.raises(ValueError):
        sessions.load(s.path, 0, True)
    with pytest.raises(ValueError):
        sessions.load(s.path, 99)


def test_unfinished_and_atomic_capture(tmp_path):
    items = [sample(8), sample(8)]
    p = tmp_path / "source.vlt"
    rec = sessions.Recorder(p, sessions.describe_items(items), "{}", "test")
    data = np.arange(12).reshape(4, 3)
    try:
        rec.write([(0, 0, data), (1, 0, data)])
        with pytest.raises(ValueError):
            rec.write([(0, 4, data), (1, 5, data)])
        assert rec.counts == [4, 4]
        with pytest.raises(ValueError):
            rec.write([(0, 4, data)], state="complete")
        assert rec.counts == [4, 4]
        with pytest.raises(ValueError):
            rec.write([(1, 4, np.full((4, 3), np.nan))])
    finally:
        rec.close()
    restored, _, state = sessions.load(p)
    assert state == "incomplete"
    assert [len(d[1]) for _, d in restored] == [4, 4]
    np.testing.assert_equal(restored[1][0].source["额外列"], data[:, 2])
    with pytest.raises(FileExistsError):
        sessions.Recorder(p, [], "{}", "test")


def test_valid_numbers_with_corrupt_bytes(tmp_path):
    run = sessions.Session([sample()], {}, 1, tmp_path)
    run.save_analysis()
    with closing(sqlite3.connect(run.path)) as db:
        with db:
            data = bytearray(db.execute("select raw from chunks").fetchone()[0])
            data[0] ^= 1
            db.execute("update chunks set raw=?", (data,))
    with pytest.raises(ValueError, match="校验失败"):
        sessions.load(run.path)


def test_v1_file(tmp_path):
    p = tmp_path / "prior.vlt"
    with closing(sqlite3.connect(p)) as db:
        with db:
            db.execute("create table run(source,state,settings,meta)")
            db.execute("create table chunks(series,pos,raw)")
            db.execute(
                "insert into run values(?,?,?,?)", ("analysis", "complete", "{}", '[["x",null,"t",4,2]]')
            )
            db.execute("insert into chunks values(0,0,?)", (np.arange(8, dtype="<f8").tobytes(),))
    data, settings, state = sessions.load(p)
    assert settings == {} and state == "complete"
    np.testing.assert_equal(data[0][1][2], [1, 3, 5, 7])
    assert sessions.timeline(p) == [] and not sessions.describe(p)["changes"]
    copy = tmp_path / "legacy-copy.vlt"
    sessions.copy_record(p, copy)
    assert sessions.timeline(copy) == []
    np.testing.assert_equal(sessions.load(copy)[0][0][1][2], data[0][1][2])


def test_api_when_paused(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = app.Api()
    api._add([sample()])
    p = {"ids": [0], "o": {"mode": "raw", "limit": 100, "paper": {}}, "seconds": 8}
    name = api._dispatch("begin", p)
    try:
        until(lambda: api._session.counts[0] > 5)
        api._dispatch("pause", True)
        time.sleep(0.15)
        frame = api._dispatch("poll", -1)
        assert "frame" in frame and frame["paused"]
        seen = {"points": frame["points"], "revision": frame["revision"]}
        assert "frame" not in api._dispatch("poll", seen)
        p["o"]["recipe"] = [{"op": "multiply", "value": 2}]
        r = api._dispatch("configureLive", p)
        assert r["revision"] == 1
        changed = api._dispatch("poll", seen)
        assert changed["frame"][3][0][1] == pytest.approx(frame["frame"][3][0][1] * 2)
        q = api._dispatch("dataTable", p | dict(live=True))
        assert q["total"] == seen["points"] and len(q["headers"]) == 3
        # The configured view was never a durable edit. Only this explicit
        # bookmark enters the history, with its own contiguous sequence.
        assert sessions.timeline(tmp_path / name)[0]["seq"] == 0
        mark = api._dispatch("pin", {"note": "sample"})
        assert mark == 1
        assert not api.call("configureLive", p | {"o": {"recipe": [{"op": "invalid"}]}})["ok"]
        assert api._session.revision == 2
    finally:
        info = api._dispatch("end", None)
    assert info["state"] == "stopped" and info["record"] == name
    assert api._dispatch("timeline", name)[0]["note"] == "sample"
    (all, ids), o, state = api._dispatch("restore", dict(file=name, revision=mark, cut=True))
    assert state == "bookmark" and all[ids[0]][2] == seen["points"]
    assert o["recipe"][0]["value"] == 2


def test_full_file_across_batches_and_standalone(tmp_path, monkeypatch):
    dest = tmp_path / "deliverable.vlt"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: dest)
    api = app.Api()
    data = [sample(80000)]
    api._add(data)
    query = dict(ids=[0], o={"mode": "raw"})
    assert "保存" in api._dispatch("exportRecord", query)
    with pytest.raises(FileExistsError):
        api._dispatch("exportRecord", query)
    restored, o, state = sessions.load(dest)
    assert state == "complete"
    np.testing.assert_equal(restored[0][1][2], data[0][1][2])
    assert len(restored[0][0].source["额外列"]) == 80000
    monkeypatch.setattr(dialogs, "select_destination", lambda _: None)
    assert api._dispatch("exportRecord", query) == "已取消"


def test_whole_record_copy_keeps_unfinished_channels_and_committed_wal_changes(tmp_path):
    items = [sample(8), sample(8)]
    path = tmp_path / "未完成.vlt"
    rec = sessions.Recorder(path, sessions.describe_items(items), "{}", "capture")
    dest = tmp_path / "完整副本.vlt"
    try:
        rec.db.execute("pragma journal_mode=WAL")
        first = np.arange(12).reshape(4, 3)
        mark = sessions.revision_row(1, [4, 4], '{"mode":"raw"}', "两路")
        rec.write([(0, 0, first), (1, 0, first + 3)], [mark])
        info = sessions.copy_record(path, dest)
        assert info["state"] == "incomplete" and info["count"] == 2
        assert info["marks"] == 1 and info["file"] == dest.name
        assert sessions.timeline(dest) == sessions.timeline(path)
        rec.write([(0, 4, first), (1, 4, first + 3)], state="complete")
    finally:
        rec.close()
    items, _, state = sessions.load(dest)
    assert state == "incomplete" and [len(cols[1]) for _, cols in items] == [4, 4]
    assert sessions.load(path)[2] == "complete"
    np.testing.assert_equal(items[1][0].source["额外列"], first[:, 2] + 3)
    assert sessions.load(dest, 1, cut=True)[2] == "bookmark"
    # The original remains in WAL mode. The copy needs no WAL, SHM or temporary directory.
    assert not list(tmp_path.glob(dest.name + "-*"))
    assert not list(tmp_path.glob(".voltlab-*"))
    with closing(sqlite3.connect(dest)) as db:
        assert db.execute("pragma journal_mode").fetchone() == ("delete",)


def test_record_copy_detects_damage_and_competing_file_without_leaving_scratch(tmp_path, monkeypatch):
    run = sessions.Session([sample()], {}, 1, tmp_path)
    run.save_analysis()
    path = run.path
    dest = tmp_path / "已存在.vlt"
    old = path.read_bytes()
    publish = sessions.publish

    def race(temp, output):
        output.write_bytes(b"other")
        publish(temp, output)

    monkeypatch.setattr(sessions, "publish", race)
    with pytest.raises(FileExistsError):
        sessions.copy_record(path, dest)
    with pytest.raises(FileExistsError):
        sessions.copy_record(path, path)
    assert dest.read_bytes() == b"other" and path.read_bytes() == old
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE chunks SET raw=zeroblob(length(raw))")
    with pytest.raises(ValueError, match="校验"):
        sessions.copy_record(path, tmp_path / "禁止.vlt")
    assert sorted(tmp_path.iterdir()) == sorted([path, dest])
