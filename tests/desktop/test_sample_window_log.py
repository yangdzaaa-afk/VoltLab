"""Synthetic IMPT streams. No instrument, device profile or files from an experiment."""

import json
import sqlite3
import zlib
from contextlib import closing
from types import SimpleNamespace

import pytest

from voltlab.acquisition.checks.impt_buffer import Feed
from voltlab.workflow.storage import waveforms, window_log
from voltlab.workflow.storage.window_frames import Buffer


def test_capture_spills_oversize_frames_and_shares_only_matching_channels():
    width = 12296
    n = waveforms.MAX_BYTES // width + 1
    buf = Buffer(width)
    pattern = [bytes([i]) * width for i in range(3)]
    for i in range(3):
        buf.append(pattern[i])
    early = buf.prefix(3)
    for i in range(3, n):
        buf.append(pattern[i % 3])
        if i % 64 == 0:
            buf.prefix(i + 1)
    raw = buf.prefix(n)
    assert not buf._pending and buf._file._rolled
    assert tuple(early) == tuple(pattern) and raw[-1] == pattern[(n - 1) % 3]
    assert raw[-1:-5:-1] == tuple(pattern[i % 3] for i in range(n - 1, n - 5, -1))
    waveforms.check(width, raw, n)
    with pytest.raises(ValueError):
        waveforms.check(width, (pattern[0],) * n, n)
    with closing(sqlite3.connect(":memory:")) as db:
        waveforms.add(db, 0, 0, early)
        waveforms.add(db, 0, 3, raw[3:])
        db.execute("insert into wave_index select 1,pos,hash from wave_index where series=0")
        assert db.execute("select count(*) from wave_data").fetchone() == (3,)
        cache = {}
        reopened = waveforms.read(db, 0, n, width, shared=cache)
        assert reopened == raw
        assert waveforms.read(db, 1, n, width, shared=cache) is reopened
        db.execute("delete from wave_index where series=1 and pos=1")
        with pytest.raises(ValueError):
            waveforms.read(db, 1, n, width, shared=cache)
        db.execute("create table no_key as select * from wave_index")
        db.execute("drop table wave_index")
        db.execute("alter table no_key rename to wave_index")
        db.execute("insert into wave_index select * from wave_index where series=1 and pos=0")
        with pytest.raises(ValueError):
            waveforms.read(db, 1, n, width, shared=cache)
        db.execute("update wave_data set raw=zeroblob(?)", (width,))
        with pytest.raises(ValueError):
            waveforms.read(db, 0, n, width, shared={})


def test_inflight_window_never_advances_a_saved_prefix():
    link = SimpleNamespace(steps=[{"slot": 1}], trace={})
    tracker = SimpleNamespace()
    feed = Feed(link, tracker)
    link.trace["series"] = {"timed_windows": feed, "phase_changes": tracker.changes}
    journal = window_log.Journal()
    feed.append({"stored": False, "raw_hex": "aa"})
    tracker.changes.append({"window": 2})
    link.steps.append({"slot": 53})
    feed.append({"stored": True})
    first = journal.checkpoint(feed, 0, final=False)
    assert len(first.rows("windows")) == 1 and not first.rows("range")
    assert len(first.rows("commands")) == 1
    link.steps.append({"slot": 11})
    second = journal.checkpoint(feed, 1, final=True)
    assert len(second.rows("commands")) == 3 and first.rows("commands")[-1] == {"slot": 1}
    assert len(second.rows("range")) == 1 and len(second.rows("windows")) == 2
    with closing(sqlite3.connect(":memory:")) as db:
        for receipt in (first, second):
            meta = {window_log.FIELD: receipt, "样品采集核查": window_log.header(link.trace)}
            window_log.write(db, [[None] * 6 + [meta]])
            doc = json.loads(json.dumps(meta))
            window_log.read(db, 0, doc)
            trace = window_log.expand(doc, SimpleNamespace(paged=True, phase=True))
            assert len(trace["series"]["phase_changes"]) == len(receipt.rows("range"))
            assert list(trace["steps"]) == list(receipt.rows("commands"))
        db.execute("update impt_log set data=? where lane=1 and pos=0", (zlib.compress(b"[{}]"),))
        with pytest.raises(ValueError, match="目录"):
            window_log.read(db, 0, json.loads(json.dumps(meta)))


def test_startup_evidence_keeps_replies_before_record_is_created():
    link = SimpleNamespace(steps=[{"slot": 1}], trace={})
    feed = Feed(link, None)
    link.trace["series"] = {"timed_windows": feed}
    assert window_log.startup_evidence(link.trace)["steps"] == [{"slot": 1}]


@pytest.mark.parametrize(
    "block",
    [
        zlib.compress(b"[{}]") + b"x",
        zlib.compress(b" " * (window_log.LIMIT + 1)),
        zlib.compress(b"[]"),
        zlib.compress(b"[{}]")[:-1],
    ],
)
def test_invalid_window_blocks_are_rejected(block):
    with pytest.raises(ValueError):
        window_log._rows(block)
