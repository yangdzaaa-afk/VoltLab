"""Append-only recording with independent raw data and analysis revisions."""

import json
import os
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from voltlab.data import phases
from voltlab.workflow import record_quality, we1_data
from voltlab.workflow.prefix import visible_name
from voltlab.workflow.storage import retention, window_log
from voltlab.workflow.storage.archive_identity import mark_managed
from voltlab.workflow.storage.channels import (
    create_chunks,
    describe_items,
    encode,
    iter_blocks,
    read_channels,
    write_chunks,
)
from voltlab.workflow.storage.publish import publish, staging
from voltlab.workflow.storage.recovery import record_reader


def home():
    return Path(os.environ["LOCALAPPDATA"]) / "VoltLab" / "Sessions"


def versioned(db):
    return db.execute("pragma user_version").fetchone()[0] >= 2


def load(path, revision=None, cut=False, *, single_input=False, raw_sample_channels=False):
    with record_reader(path) as db:
        source, state, settings, meta = db.execute(
            "select source,state,settings,meta from run"
        ).fetchone()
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
        rows = json.loads(meta)
        if (
            not isinstance(settings, dict)
            or not rows
            or (counts is not None and len(counts) != len(rows))
        ):
            raise ValueError("记录清单不完整")
        context = settings.get("capture")
        independent = current and we1_data.independent(context, rows, source)
        sample_phases = (
            current
            and isinstance(context, dict)
            and context.get("phased") is True
            and context.get("method") in ("CP", "BE", "PSA")
            and (source, context.get("origin"))
            in (("capture", "sample-transport-replay"), ("instrument", "sample-usb"))
        )
        split = (
            not sample_phases
            and source == "capture"
            and current
            and isinstance(context, dict)
            and context.get("phased") is True
        )
        result = read_channels(
            db,
            rows,
            complete=state == "complete",
            current=current,
            counts=counts,
            recording=True,
            single_input=single_input and current and source == "instrument",
            adc_origin=(
                context["origin"]
                if single_input
                and current
                and isinstance(context, dict)
                and context.get("method")
                in ("CV", "LSV", "i-t", "CP", "CPCR", "ISTEP", "CA", "CC", "STEP")
                and (source, context.get("origin"))
                in (("capture", "sample-transport-replay"), ("instrument", "sample-usb"))
                else None
            ),
            frame_input=(
                single_input
                and current
                and source == "capture"
                and isinstance(context, dict)
                and context.get("origin") == "synthetic"
                and isinstance(settings.get("batch"), dict)
                and settings["batch"].get("transport") == "memory-usb"
            ),
            split=split,
            independent=independent or sample_phases,
        )
        if (
            counts is None
            and state in ("complete", "stopped")
            and isinstance(context, dict)
            and context.get("origin") in ("sample-usb", "sample-transport-replay")
        ):
            from voltlab.workflow import sample_bytes

            sample_bytes.verify(result)
        if isinstance(context, dict) and context.get("origin") == "we1-program":
            from voltlab.workflow.passive_record import verify

            verify(result, settings, state, prefix=counts is not None)
        if isinstance(context, dict) and context.get("origin") == "we1-impedance":
            from voltlab.workflow.external_impedance_record import verify

            verify(result, settings, state, prefix=counts is not None)
        if independent and state == "complete" and counts is None:
            we1_data.check_complete(result)
        if independent and state == "stopped" and counts is None and result and len(result[0][1][1]) >= 2:
            meta = result[0][0].metadata
            if "实验方案" in meta or "design" in (meta.get("WE1 原始记录") or {}):
                we1_data.check_complete(result, stopped=True)
        if sample_phases and context["method"] == "PSA":
            from voltlab.workflow import psa_sample

            psa_sample.validate(result, complete=state == "complete" and counts is None)
        elif sample_phases and context["method"] == "BE":
            from voltlab.workflow import be_sample

            be_sample.validate(result, complete=state == "complete" and counts is None)
        elif sample_phases:
            from voltlab.workflow.current_sample import validate_order

            if not all(phases.sample_hold(n) for n, _ in result):
                raise ValueError("恒流保持通道的采集类型不一致")
            validate_order(result, context, complete=state == "complete" and counts is None)
        if sample_phases:
            inspect_only = single_input and state != "complete" and max(len(d[1]) for _, d in result) == 1
            if not (raw_sample_channels or inspect_only):
                result = phases.available(result, settings)
        if split:
            from voltlab.workflow.phase_report import verify_background

            phases.validate(result)
            verify_background(result)
            result = phases.available(result, settings)
        # Early USB OCPT saves carried no electrode conditions. Treat those
        # floating inputs as native volts, including revision and partial views.
        # Do not mutate the file or infer an offset from another experiment.
        if (
            source == "instrument"
            and isinstance(context, dict)
            and context.get("method") == "OCPT"
            and context.get("origin") == "isolated"
            and settings.get("basis") == "raw"
            and "ref" not in settings
            and settings.get("shift") in ("", None)
            and len(result) == 1
            and result[0][1][0] == "V"
            and result[0][0].technique == "OCPT"
        ):
            settings.update(basis="original", shift="")
            name = result[0][0]
            name.metadata = dict(name.metadata or {}, 未记录参比=True)
    return result, settings, ("bookmark" if counts is not None else state)


def _acquisition_label(details):
    config = details.get("检查设置")
    if isinstance(config, dict):
        low, high = config.get("low"), config.get("high")
        if config.get("method") == "IMP" and all(
            type(v) in (int, float) and 0 < v <= 1e8 for v in (low, high)
        ):
            return f"{high:g} → {low:g} Hz"
        for key, unit in (
            ("rate", "mV/s"),
            ("frequency", "Hz"),
            ("period_ms", "ms 周期"),
            ("hold_ms", "ms 保持"),
            ("phase_ms", "ms 阶段"),
        ):
            v = config.get(key)
            if type(v) in (int, float) and 0 < v <= 1e8:
                return f"{v:g} {unit}"
    interval = details.get("采样间隔 / s")
    if type(interval) in (int, float) and 0 < interval <= 1e6:
        return f"每 {interval * 1000:g} ms" if interval < 1 else f"每 {interval:g} s"
    return ""


def describe(path):
    with record_reader(path) as db:
        source, state, settings, meta = db.execute("select * from run").fetchone()
        o = json.loads(settings)
        rows = json.loads(meta)
        details = rows[0][6] if len(rows[0]) > 6 and isinstance(rows[0][6], dict) else {}
        # Method names alone cannot distinguish detached checks from sample runs.
        capture = o.get("capture")
        origin = capture.get("origin") if isinstance(capture, dict) else None
        known_input = (source, origin) in (
            ("instrument", "isolated"),
            ("instrument", "sample-usb"),
            ("capture", "sample-transport-replay"),
        )
        cutoff = details.get("运行中截止点")
        reached = (
            known_input
            and origin in ("sample-usb", "sample-transport-replay")
            and state in ("stopped", "complete")
            and type(cutoff) is int
            and cutoff > 0
        )
        changes = marks = 0
        if versioned(db):
            changes, marks = db.execute("select count(*),sum(note!='') from revisions").fetchone()
        try:
            temporary = retention.temporary_label(db, path, home())
        except KeyError:
            temporary = False
        return dict(
            file=path.name,
            **({"temporaryRecovery": True} if temporary else {}),
            **({"captureOrigin": origin} if known_input else {}),
            **({"operatorStopIndex": cutoff} if reached else {}),
            finish=details.get("接收状态"),
            started=details.get("开始时间") if isinstance(details.get("开始时间"), str) else "",
            **record_quality.summarize(db, source, state, rows, o),
            conditions=_acquisition_label(details) if source == "instrument" else "",
            internal=details.get("内置电阻") is True,
            **({"we1": details.get("输入文件") or "实时采集"} if "外接模拟电解池" in details else {}),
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
    with record_reader(path) as db:
        if not versioned(db):
            return []
        rows = []
        meta = json.loads(db.execute("select meta from run").fetchone()[0])
        query = "select seq,stamp,counts,note,settings from revisions order by seq desc"
        for seq, stamp, counts, note, settings in db.execute(query):
            cfg = json.loads(settings)
            n = json.loads(counts)
            capture = cfg.get("capture") or {}
            independent = capture.get("origin") == we1_data.LIVE
            channel = capture.get("channel")
            label = None
            if type(channel) is int and 0 <= channel < len(meta) and len(meta) > 1:
                details = meta[channel][6] if len(meta[channel]) > 6 else None
                label = (details or {}).get("通道") or f"通道 {channel + 1}"
            rows.append(
                dict(
                    seq=seq,
                    stamp=stamp,
                    points=sum(n) if independent or capture.get("phased") or not capture else n[0],
                    available=(max(n) if independent or capture.get("phased") else min(n)) >= 2,
                    channel="跟随阶段" if capture.get("followPhase") else label,
                    note=note,
                    mode=cfg.get("mode", "raw"),
                    steps=len(cfg.get("recipe", [])),
                )
            )
        return rows


def copy_record(path, destination):
    """Preserve all channels, marks and revisions in one consistent SQLite snapshot."""
    if path.suffix.lower() != ".vlt" or destination.suffix.lower() != ".vlt":
        raise ValueError("请选择 VLT 记录")
    with staging(destination) as temp:
        try:
            with record_reader(path) as source, closing(sqlite3.connect(temp)) as target:
                # The read transaction includes all committed pages, even with an active WAL.
                source.execute("select state from run").fetchone()
                source.backup(target)
                target.execute("pragma trusted_schema=OFF")
                # The portable copy must reopen by itself, including from a read-only directory.
                if target.execute("pragma journal_mode=DELETE").fetchone() != ("delete",):
                    raise ValueError("无法生成独立的 VLT 副本")
                if target.execute("pragma quick_check(1)").fetchone() != ("ok",):
                    raise ValueError("VLT 文件校验失败")
            # Validate both the compressed channels and saved revision entries before publishing.
            summary = describe(temp)
            load(temp, single_input=True)
            timeline(temp)
        except (
            sqlite3.DatabaseError,
            TypeError,
            KeyError,
            IndexError,
            OverflowError,
            RecursionError,
        ) as exc:
            raise ValueError("无法另存记录，请检查 VLT 文件是否完整") from exc
        publish(temp, destination)
        return dict(summary, file=destination.name)


def revision_row(seq, counts, settings, note=""):
    return seq, datetime.now().isoformat(timespec="milliseconds"), encode(counts), note, settings


class Recorder:
    """One thread owns the writer. Complete batches are committed together."""

    def __init__(self, path, meta, initial, source, *, flexible=(), temporary_id=None):
        self.meta = meta
        if not all(type(i) is int and 0 <= i < len(meta) for i in flexible):
            raise ValueError("可变采样长度的通道无效")
        self.flexible = frozenset(flexible)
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
                create_chunks(db)
                db.execute("create table revisions(seq integer primary key,stamp,counts,note,settings)")
                db.execute(
                    "insert into run values(?,?,?,?)", (source, "incomplete", initial, encode(meta))
                )
                db.execute(
                    "insert into revisions values(?,?,?,?,?)", revision_row(0, self.counts, initial)
                )
                try:
                    archive_root = home()
                except KeyError:
                    archive_root = None
                mark_managed(db, path, archive_root, source, temporary_id=temporary_id)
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
        db = self.db
        with db:
            next_counts = write_chunks(db, self.meta, self.counts, blocks)
            if revisions:
                db.executemany("insert into revisions values(?,?,?,?,?)", revisions)
                db.execute("update run set settings=?", (revisions[-1][4],))
            if state:
                if state not in ("stopped", "complete"):
                    raise ValueError("记录尚未完整，不能标为完成")
                if state == "complete":
                    planned = [r[3] for r in self.meta]
                    # An immediate PSA endpoint can leave exactly one real word in
                    # one phase. Never draw it as a curve or duplicate that word.
                    has_pair = (
                        len(planned) == 2
                        and self.flexible == {0, 1}
                        and max(next_counts) >= 2
                        and all(r[5] == "PSA" for r in self.meta)
                        and meta
                        and (meta[-1][6] or {})
                        .get("样品采集核查", {})
                        .get("series", {})
                        .get("terminal_hex")
                        == "63"
                    )
                    for i in self.flexible:
                        if not (1 if has_pair else 2) <= next_counts[i] <= planned[i]:
                            raise ValueError("可变长度的通道未收到两个有效点")
                        planned[i] = next_counts[i]
                    if next_counts != planned:
                        raise ValueError("记录尚未完整，不能标为完成")
                    if self.flexible:
                        meta = [(*r[:3], planned[i], *r[4:]) for i, r in enumerate(meta or self.meta)]
                db.execute("update run set state=?", (state,))
            if meta is not None:
                window_log.write(db, meta)
                db.execute("update run set meta=?", (encode(meta),))
        self.counts = next_counts
        if meta is not None:
            self.meta = meta

    def close(self):
        self.db.close()


class Recording:
    """Common writer and durable sample snapshots for playback and incoming signals."""

    def __init__(self, items, settings, meta, folder=None, destination=None, *, capture=False):
        self.meta = meta
        self.items = items
        folder = folder or home()
        folder.mkdir(exist_ok=True, parents=True)
        self.temporary_id = None
        if capture:
            try:
                archive_root = home()
            except KeyError:
                archive_root = None
            if archive_root is not None:
                self.temporary_id = retention.new_temporary_id(
                    archive_root, folder, settings, destination=destination
                )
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
        # Display revisions and explicitly saved revisions are independent.
        # Temporary analysis changes must neither wake the writer nor become
        # a new SQLite analysis revision after raw data is committed.
        self.revision = 0
        self.queued_revision = 0
        self.queued_settings = self.initial
        self.saved_revision = 0
        self.pending = []
        self.accepting = True
        self.thread = threading.Thread(target=self._work, daemon=True)

    def start(self):
        self.thread.start()

    def request_stop(self):
        self.stop.set()

    def close(self):
        self.request_stop()
        if self.thread.ident is not None:
            self.thread.join()

    def _received(self):
        return min(self.counts)

    def change(self, settings, note="", *, persist=True):
        """Change the visible draft; enqueue a revision only for explicit save.

        Persistent callers receive the durable sequence (used by bookmarks).
        Draft-only callers receive the display revision (used by live polling).
        """
        data = encode(settings)
        if len(data) > 1000000 or len(note) > 240:
            raise ValueError("设置或标记过长")
        if note and not persist:
            raise ValueError("标记必须显式保存")
        with self.lock:
            if not self.accepting:
                raise ValueError("本次记录已结束，可将修改另存为分析记录")
            if note and self._received() < 2:
                raise ValueError("请在收到两个点后再添加标记")
            save = persist and (bool(note) or data != self.queued_settings)
            if data != self.serialized or save:
                self.settings = json.loads(data)
                self.serialized = data
                self.revision += 1
            if save:
                self.queued_revision += 1
                self.queued_settings = data
                self.pending.append(revision_row(self.queued_revision, self.counts, data, note))
            return self.queued_revision if persist else self.revision

    def _commit(self, rec, counts, state=None, *, items=None, meta=None, publish_state=True):
        source = self.items if items is None else items
        with self.lock:
            changes, self.pending = self.pending, []
            if state:
                self.accepting = False

        rec.write(iter_blocks(source, self.counts, counts), changes, state, meta=meta)
        with self.lock:
            self.counts = counts
            self.items = source
            if meta is not None:
                self.meta = meta
            if changes:
                self.saved_revision = changes[-1][0]
                self.published = json.loads(changes[-1][4])
            if state and publish_state:
                self.state = state

    def snapshot(self):
        with self.lock:
            return self._snapshot()

    def _snapshot(self):
        result = []
        for (name, (k, x, y, f)), n in zip(self.items, self.counts):
            if n >= 2:
                title = visible_name(name, n)
                result.append((title, (k, x[:n], y[:n], None if f is None else f[:n])))
        return result, dict(
            state=self.state,
            points=sum(self.counts),
            total=self.total,
            file=str(self.path),
            error=self.error,
            revision=self.revision,
            saved=self.saved_revision,
            draft=self.serialized != self.queued_settings,
            savePending=self.saved_revision < self.queued_revision,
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
