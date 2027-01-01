"""Append-only VLT blocks for IMPT command replies, timing decisions and gain probes.

The manifest is ordinary JSON. Its in-process attachment owns private scratch
storage so a reader need not keep a connection open or trust a file path.
"""

import json
import sqlite3
import zlib
from array import array
from bisect import bisect_right
from collections.abc import Sequence
from copy import deepcopy
from hashlib import sha256
from tempfile import SpooledTemporaryFile
from threading import Lock
from weakref import finalize

from voltlab.acquisition.checks.impt_buffer import Feed

FIELD = "IMPT 分块回执"
LIMIT = 512 * 1024
KINDS = ("commands", "windows", "range")


def _rows(data):
    try:
        codec = zlib.decompressobj()
        block = codec.decompress(data, LIMIT + 1)
        if not codec.eof or codec.unused_data or len(block) > LIMIT:
            raise ValueError("定时记录块的解压长度或结尾异常")
        rows = json.loads(block.decode("utf8"))
        if type(rows) is not list or not rows or any(type(row) is not dict for row in rows):
            raise ValueError("定时记录块为空或格式异常")
        return rows
    except (zlib.error, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("定时记录块已损坏") from exc


class _Blocks:
    def __init__(self):
        self.data = SpooledTemporaryFile(max_size=LIMIT)
        finalize(self, self.data.close)
        self.ends = array("Q", [0])
        self.counts = array("Q", [0])
        self.digest = sha256()
        self.lock = Lock()

    def __len__(self):
        return len(self.ends) - 1

    def add(self, data, n):
        with self.lock:
            self.data.seek(self.ends[-1])
            if self.data.write(data) != len(data):
                raise OSError("定时记录块保存不完整")
            self.ends.append(self.ends[-1] + len(data))
            self.counts.append(self.counts[-1] + n)
            self.digest.update(sha256(data).digest())

    def block(self, i):
        with self.lock:
            self.data.seek(self.ends[i])
            size = self.ends[i + 1] - self.ends[i]
            data = self.data.read(size)
        if len(data) != size:
            raise OSError("缺少 IMPT 回执块")
        return data

    def extend(self, rows):
        parts = []
        size = 2
        for row in rows:
            part = json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
            if len(part) + 2 > LIMIT:
                raise ValueError("定时窗口记录过长")
            if size + len(part) + 1 > LIMIT and parts:
                self.add(zlib.compress(b"[" + b",".join(parts) + b"]", 1), len(parts))
                parts = []
                size = 2
            parts.append(part)
            size += len(part) + 1
        if parts:
            self.add(zlib.compress(b"[" + b",".join(parts) + b"]", 1), len(parts))

    def manifest(self):
        return [len(self), self.counts[-1], self.digest.hexdigest()]


class Rows(Sequence):
    """An immutable prefix. Only one decoded page per cursor is cached."""

    def __init__(self, source, indices):
        self._source = source
        self._indices = indices
        self._current = None

    def __len__(self):
        return len(self._indices)

    def __getitem__(self, key):
        ix = self._indices[key]
        if isinstance(ix, range):
            return Rows(self._source, ix)
        chunk = self._current
        if chunk is None or not chunk[0] <= ix < chunk[0] + len(chunk[1]):
            j = bisect_right(self._source.counts, ix) - 1
            chunk = self._source.counts[j], _rows(self._source.block(j))
            self._current = chunk
        return chunk[1][ix - chunk[0]]


class Receipt(dict):
    def __init__(self, sources):
        self._sources = sources
        super().__init__((k, sources[k].manifest()) for k in KINDS)

    def __deepcopy__(self, memo):
        # Prefix lengths in the fresh manifest must not advance with the live writer.
        return self

    def rows(self, key):
        return Rows(self._sources[key], range(self[key][1]))


class Journal:
    def __init__(self):
        self.sources = {k: _Blocks() for k in KINDS}

    def checkpoint(self, feed, count, *, final):
        if isinstance(feed, Feed):
            batch = feed.take_batch(count, final=final)
            if batch:
                for k, rows in zip(KINDS, batch, strict=True):
                    self.sources[k].extend(rows)
        return Receipt(self.sources)


def header(trace):
    series = trace.get("series", {})
    if not isinstance(series.get("timed_windows"), Feed):
        return deepcopy(trace)
    small = {k: v for k, v in trace.items() if k not in ("steps", "series")}
    small["series"] = {
        k: v
        for k, v in series.items()
        if k not in ("timed_windows", "phase_changes", "fixed_changes", "fixed_downshift")
    }
    return deepcopy(small)


def startup_evidence(trace):
    """A cancelled calibration may have no recorder yet, only setup replies."""
    small = header(trace)
    feed = trace.get("series", {}).get("timed_windows")
    if isinstance(feed, Feed):
        if len(feed) or len(feed.changes):
            raise ValueError("定时测量已开始，未找到对应的分块回执")
        small["steps"] = list(feed.steps.take(len(feed.steps)))
    return small


def expand(meta, plan):
    trace = meta["样品采集核查"]
    if not getattr(plan, "paged", False):
        return trace
    receipt = meta.get(FIELD)
    if not isinstance(receipt, Receipt):
        raise ValueError("定时记录缺少分块回执")
    series = trace["series"].copy()
    if "steps" in trace or any(
        k in series for k in ("timed_windows", "phase_changes", "fixed_changes", "fixed_downshift")
    ):
        raise ValueError("定时记录回执冲突")
    series["timed_windows"] = receipt.rows("windows")
    changes = receipt.rows("range")
    if plan.phase:
        series["phase_changes"] = changes
    elif changes:
        series["fixed_changes"] = changes
    return dict(trace, series=series, steps=receipt.rows("commands"))


def write(db, meta):
    for i, record in enumerate(meta):
        info = record[6] if len(record) > 6 else None
        if not info or FIELD not in info:
            continue
        receipt = info[FIELD]
        if not isinstance(receipt, Receipt):
            raise ValueError("无法保存没有原始块的定时回执")
        db.execute(
            "create table if not exists impt_log(series integer, lane integer, pos integer, data blob not null,primary key(series,lane,pos))"
        )
        for index, k in enumerate(KINDS):
            at = db.execute(
                "select max(pos) from impt_log where series=? and lane=?", (i, index)
            ).fetchone()[0]
            start = 0 if at is None else at + 1
            stop = receipt[k][0]
            if start > stop:
                raise ValueError("定时记录块发生回退")
            source = receipt._sources[k]
            db.executemany(
                "insert into impt_log values (?,?,?,?)",
                ((i, index, j, source.block(j)) for j in range(start, stop)),
            )


def read(db, series, meta):
    if FIELD not in meta:
        return
    doc = meta[FIELD]
    if type(doc) is not dict or doc.keys() != set(KINDS):
        raise ValueError("定时记录缺少回执目录")
    sources = {k: _Blocks() for k in KINDS}
    try:
        for lane, pos, data in db.execute(
            "select lane,pos,case when length(data)<=? then data end from impt_log where series=? order by lane,pos",
            (LIMIT + 1024, series),
        ):
            if type(lane) is not int or not 0 <= lane < len(KINDS) or type(data) is not bytes:
                raise ValueError("定时回执类型或长度异常")
            source = sources[KINDS[lane]]
            if type(pos) is not int or pos != len(source):
                raise ValueError("定时回执次序异常")
            source.add(data, len(_rows(data)))
    except sqlite3.Error as exc:
        raise ValueError("找不到定时回执块") from exc
    result = Receipt(sources)
    if json.dumps(result, sort_keys=True) != json.dumps(doc, sort_keys=True):
        raise ValueError("定时回执块与目录不符")
    meta[FIELD] = result


def include_in_digest(db, digest, count):
    if not db.execute("select 1 from sqlite_master where type='table' and name='impt_log'").fetchone():
        return
    digest.update(b"IMPT-blocks-v1")
    for s, k, i, block in db.execute(
        "select series,lane,pos,case when length(data)<=? then data end from impt_log order by series,lane,pos",
        (LIMIT + 1024,),
    ):
        if (
            type(s) is not int
            or not 0 <= s < count
            or type(k) is not int
            or not 0 <= k < len(KINDS)
            or type(i) is not int
            or i < 0
            or type(block) is not bytes
        ):
            raise ValueError("项目中定时回执编号或长度异常")
        digest.update(f"{s}-{k}-{i}:".encode() + sha256(block).digest())
