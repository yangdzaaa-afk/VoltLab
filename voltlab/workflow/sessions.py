"""Append-only recording with independent raw data and analysis revisions."""

import json
import os
import sqlite3
import threading
import time
import uuid
import zlib
from contextlib import closing
from datetime import datetime
from pathlib import Path

import numpy as np

from voltlab.data import TraceName


def home():
    return Path(os.environ["LOCALAPPDATA"]) / "VoltLab" / "Sessions"


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def reader(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    db.execute("pragma trusted_schema=OFF")
    db.execute("pragma query_only=ON")
    db.execute("begin")
    return db


def versioned(db):
    return db.execute("pragma user_version").fetchone()[0] >= 2


def load(path, revision=None, cut=False):
    with closing(reader(path)) as db:
        state, settings, meta = db.execute("select state,settings,meta from run").fetchone()
        current = versioned(db)
        if state not in ("complete", "stopped", "incomplete"):
            raise ValueError("未知的记录状态")
        counts = None
        if revision is not None:
            rv = (
                db.execute("select settings,counts from revisions where seq=?", (revision,)).fetchone()
                if current
                else None
            )
            if not rv:
                raise ValueError("未找到这次分析变更")
            settings = rv[0]
            if cut:
                counts = json.loads(rv[1])
        settings = json.loads(settings)
        result = []
        rows = json.loads(meta)
        if (
            not isinstance(settings, dict)
            or not rows
            or (counts is not None and len(counts) != len(rows))
        ):
            raise ValueError("记录清单不完整")
        query = (
            "select pos,raw,crc from chunks where series=? order by pos"
            if current
            else "select pos,raw,null from chunks where series=? order by pos"
        )
        for i, (label, rate, k, n, cols, *extra) in enumerate(rows):
            name = TraceName(label)
            name.scan = rate
            name.technique = extra[0] if extra else None
            name.metadata = extra[1] if len(extra) > 1 and isinstance(extra[1], dict) else None
            labels = extra[2] if len(extra) > 2 else []
            primary = 3 if k == "Z" else 2
            if (
                not isinstance(labels, list)
                or len(labels) > 128
                or not all(isinstance(v, str) for v in labels)
                or len(labels) != len(set(labels))
                or cols != primary + len(labels)
                or not isinstance(n, int)
                or n < 2
            ):
                raise ValueError("记录通道或长度异常")
            buf = bytearray()
            for at, raw, crc in db.execute(query, (i,)):
                if at * cols * 8 != len(buf) or not raw or len(raw) % (8 * cols):
                    raise ValueError("数据不连续或分块不完整")
                if current and zlib.crc32(raw) != crc:
                    raise ValueError(f"第 {i + 1} 条记录从第 {at + 1} 点起的数据块校验失败")
                buf.extend(raw)
            if len(buf) < 16 * cols:
                raise ValueError("记录尚不足两个点")
            arr = np.frombuffer(buf, dtype="<f8").reshape(-1, cols)
            if not np.isfinite(arr).all():
                raise ValueError("记录包含非有限数值")
            if len(arr) > n or (state == "complete" and len(arr) != n):
                raise ValueError("记录长度与清单不匹配")
            if counts is not None:
                if not isinstance(counts[i], int) or not 2 <= counts[i] <= len(arr):
                    raise ValueError("此时尚无完整数据点，请恢复设置到全部数据")
                arr = arr[: counts[i]]
            if len(arr) < n:
                name.metadata = dict(name.metadata or {}, 已记录点数=len(arr), 计划点数=n)
            name.source = {key: arr[:, j] for j, key in enumerate(labels, primary)}
            if counts is not None and settings.get("capture") and len(arr) < n:
                info = dict(name.metadata or {})
                # A bookmark describes the stored prefix, not later terminal status or bytes.
                for key in ("恢复提示", "完整输入块 SHA-256", "输入块数", "换算字节数"):
                    info.pop(key, None)
                if "溢出标志" in name.source:
                    info["溢出点数"] = int(np.count_nonzero(name.source["溢出标志"]))
                info.update(接收状态="标记时刻", 有效点数=len(arr))
                name.metadata = info
            result.append((name, (k, arr[:, 0], arr[:, 1], arr[:, 2] if k == "Z" else None)))
    return result, settings, ("bookmark" if counts is not None else state)


def describe(path):
    with closing(reader(path)) as db:
        source, state, settings, meta = db.execute("select * from run").fetchone()
        o = json.loads(settings)
        rows = json.loads(meta)
        changes = marks = 0
        if versioned(db):
            changes, marks = db.execute("select count(*),sum(note!='') from revisions").fetchone()
        return dict(
            file=path.name,
            source=source,
            state=state,
            first=rows[0][0],
            changes=max(0, changes - 1),
            marks=marks or 0,
            count=len(rows),
            mode=o.get("mode", "raw"),
            plan=(o.get("conditionsFrom") or {}).get("name", ""),
            technique=rows[0][5] if len(rows[0]) > 5 else "",
            sample=o.get("sample", ""),
        )


def timeline(path):
    with closing(reader(path)) as db:
        if not versioned(db):
            return []
        rows = []
        query = "select seq,stamp,counts,note,settings from revisions order by seq desc"
        for seq, stamp, counts, note, settings in db.execute(query):
            cfg = json.loads(settings)
            n = json.loads(counts)
            rows.append(
                dict(
                    seq=seq,
                    stamp=stamp,
                    points=n[0] if cfg.get("capture") else sum(n),
                    available=min(n) >= 2,
                    note=note,
                    mode=cfg.get("mode", "raw"),
                    steps=len(cfg.get("recipe", [])),
                )
            )
        return rows


def describe_items(items, *, planned=None):
    meta = []
    for n, (k, x, y, f) in items:
        extra = getattr(n, "source", None) or {}
        cols = (2 if f is None else 3) + len(extra)
        if (
            (len(x) < 2 if planned is None else type(planned) is not int or planned < max(2, len(x)))
            or len(x) != len(y)
            or (k == "Z") != (f is not None)
            or (f is not None and len(f) != len(x))
            or len(extra) > 128
            or any(len(v) != len(x) for v in extra.values())
        ):
            raise ValueError("记录列数量或长度异常")
        meta.append(
            (
                str(n),
                getattr(n, "scan", None),
                k,
                len(x) if planned is None else planned,
                cols,
                getattr(n, "technique", None),
                getattr(n, "metadata", None),
                list(extra),
            )
        )
    return meta


def revision_row(seq, counts, settings, note=""):
    return seq, datetime.now().isoformat(timespec="milliseconds"), encode(counts), note, settings


class Recorder:
    """One thread owns the writer. Complete batches are committed together."""

    def __init__(self, path, meta, initial, source):
        self.meta = meta
        self.counts = [0] * len(meta)
        with path.open("xb"):
            pass
        db = self.db = sqlite3.connect(path)
        try:
            db.execute("pragma synchronous=FULL")
            db.execute("begin")
            with db:
                db.execute("pragma user_version=2")
                db.execute("create table run(source,state,settings,meta)")
                db.execute(
                    "create table chunks(series integer,pos integer,raw blob,crc integer,primary key(series,pos))"
                )
                db.execute("create table revisions(seq integer primary key,stamp,counts,note,settings)")
                db.execute(
                    "insert into run values(?,?,?,?)", (source, "incomplete", initial, encode(meta))
                )
                db.execute(
                    "insert into revisions values(?,?,?,?,?)", revision_row(0, self.counts, initial)
                )
        except Exception:
            db.close()
            raise

    def write(self, blocks, revisions=(), state=None, *, meta=None):
        # A growing acquisition may update its status and label. The recorded
        # channel order, units, schema and planned row counts cannot change.
        if meta is not None and (
            len(meta) != len(self.meta)
            or any(a[1:6] != b[1:6] or a[7:] != b[7:] for a, b in zip(self.meta, meta))
        ):
            raise ValueError("采集通道或列定义已变化")
        next_counts = self.counts.copy()
        db = self.db
        with db:
            for i, pos, matrix in blocks:
                if not 0 <= i < len(self.meta) or next_counts[i] != pos:
                    raise ValueError("记录块顺序或通道不符")
                a = np.asarray(matrix, dtype="<f8", order="C")
                if a.ndim != 2 or not len(a) or a.shape[1] != self.meta[i][4] or not np.isfinite(a).all():
                    raise ValueError("通道数或记录值异常")
                if pos + len(a) > self.meta[i][3]:
                    raise ValueError("记录超过计划点数")
                raw = a.tobytes()
                db.execute("insert into chunks values (?,?,?,?)", (i, pos, raw, zlib.crc32(raw)))
                next_counts[i] += len(a)
            if meta is not None:
                db.execute("update run set meta=?", (encode(meta),))
            if revisions:
                db.executemany("insert into revisions values(?,?,?,?,?)", revisions)
                db.execute("update run set settings=?", (revisions[-1][4],))
            if state:
                if state not in ("stopped", "complete") or (
                    state == "complete" and next_counts != [r[3] for r in self.meta]
                ):
                    raise ValueError("记录尚未完整，不能标为完成")
                db.execute("update run set state=?", (state,))
        self.counts = next_counts
        if meta is not None:
            self.meta = meta

    def close(self):
        self.db.close()


class Recording:
    """Common writer and durable sample snapshots for playback and incoming signals."""

    def __init__(self, items, settings, meta, folder=None, destination=None):
        self.meta = meta
        self.items = items
        folder = folder or home()
        folder.mkdir(exist_ok=True, parents=True)
        self.path = destination or folder / (
            datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:10] + ".vlt"
        )
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.paused = threading.Event()
        self.counts = [0] * len(items)
        self.total = sum(m[3] for m in self.meta)
        self.state = "running"
        self.error = ""
        self.initial = encode(settings)
        self.published = json.loads(self.initial)
        self.settings = json.loads(self.initial)
        self.serialized = self.initial
        self.revision = 0
        self.saved_revision = 0
        self.pending = []
        self.accepting = True
        self.thread = threading.Thread(target=self._work, daemon=True)

    def start(self):
        self.thread.start()

    def close(self):
        self.stop.set()
        if self.thread.ident is not None:
            self.thread.join()

    def change(self, settings, note=""):
        data = encode(settings)
        if len(data) > 1000000 or len(note) > 240:
            raise ValueError("设置或标记过长")
        with self.lock:
            if not self.accepting:
                raise ValueError("本次记录已结束，可将修改另存为分析记录")
            if not note and data == self.serialized:
                return self.revision
            if note and min(self.counts) < 2:
                raise ValueError("请在收到两个点后再添加标记")
            self.settings = json.loads(data)
            self.serialized = data
            self.revision += 1
            self.pending.append(revision_row(self.revision, self.counts, data, note))
            return self.revision

    def _commit(self, rec, counts, state=None, *, items=None, meta=None):
        source = self.items if items is None else items
        with self.lock:
            changes, self.pending = self.pending, []
            if state:
                self.accepting = False

        def blocks():
            for i, ((name, (_, x, y, f)), at, end) in enumerate(zip(source, self.counts, counts)):
                if end <= at:
                    continue
                # Limit temporary allocations even on a full-rate catch-up.
                arrays = (
                    [x, y]
                    + ([f] if f is not None else [])
                    + list((getattr(name, "source", None) or {}).values())
                )
                for j in range(at, end, 32768):
                    yield i, j, np.column_stack([a[j : min(end, j + 32768)] for a in arrays])

        rec.write(blocks(), changes, state, meta=meta)
        with self.lock:
            self.counts = counts
            self.items = source
            if meta is not None:
                self.meta = meta
            if changes:
                self.saved_revision = changes[-1][0]
                self.published = json.loads(changes[-1][4])
            if state:
                self.state = state

    def snapshot(self):
        with self.lock:
            return self._snapshot()

    def _snapshot(self):
        result = []
        for (name, (k, x, y, f)), n in zip(self.items, self.counts):
            if n >= 2:
                if getattr(name, "source", None):
                    title = TraceName(name)
                    title.metadata = name.metadata
                    title.technique = name.technique
                    title.scan = name.scan
                    title.source = {k: v[:n] for k, v in name.source.items()}
                else:
                    title = name
                result.append((title, (k, x[:n], y[:n], None if f is None else f[:n])))
        return result, dict(
            state=self.state,
            points=sum(self.counts),
            total=self.total,
            file=str(self.path),
            error=self.error,
            revision=self.revision,
            saved=self.saved_revision,
            paused=self.paused.is_set(),
        )


class Session(Recording):
    def __init__(self, items, settings, seconds, folder=None, destination=None):
        if not items or len({d[0] for _, d in items}) != 1 or not 1 <= seconds <= 600:
            raise ValueError("请选择同类曲线")
        self.seconds = seconds
        super().__init__(items, settings, describe_items(items), folder, destination)

    def save_analysis(self, *, source="analysis"):
        self._work(instant=True, source=source)
        if self.state != "complete":
            raise IOError(self.error or "保存不完整")
        return self.path.name

    def _work(self, instant=False, source="analysis"):
        rec = None
        try:
            rec = Recorder(self.path, self.meta, self.initial, source if instant else "replay")
            elapsed = 0
            last = time.monotonic()
            while True:
                now = time.monotonic()
                if not self.paused.is_set() and not self.stop.is_set():
                    elapsed += now - last
                ratio = 1 if instant else min(1, elapsed / self.seconds)
                counts = [max(2, int(m[3] * ratio)) for m in self.meta]
                if self.stop.is_set() and not instant:
                    counts = [max(2, c) for c in self.counts]
                state = (
                    "complete" if sum(counts) == self.total else "stopped" if self.stop.is_set() else None
                )
                self._commit(rec, counts, state)
                if state:
                    break
                last = now
                self.stop.wait(0.10)
        except Exception as exc:
            with self.lock:
                self.error = str(exc)
                self.state = "error"
                self.accepting = False
        finally:
            if rec is not None:
                rec.close()
