"""Snapshot, restore, replay controls and revision-aware incremental previews."""

import json
import re
import sqlite3
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

import numpy as np

from voltlab.data import TraceName
from voltlab.desktop import dialogs
from voltlab.desktop.controllers import live_figure
from voltlab.desktop.controllers.plotting import display
from voltlab.desktop.controllers.record_directory import identity as _identity
from voltlab.reporting import live_current
from voltlab.reporting.paper import get_bounds
from voltlab.reporting.preview import capture_bounds
from voltlab.workflow import live_readout, sessions, we1_data, we1_import
from voltlab.workflow.components import group_labels
from voltlab.workflow.instrument import InstrumentStream
from voltlab.workflow.pipeline import prepare, raw_view
from voltlab.workflow.sample_live import SampleStream
from voltlab.workflow.storage import archive, retention
from voltlab.workflow.storage.publish import publish, staging
from voltlab.workflow.streaming import Stream
from voltlab.workflow.we1_live import We1Stream


def record_directory_list(api, cmd, p):
    if type(p) is not dict or set(p) != {"children"} or type(p["children"]) is not bool:
        raise ValueError("请选择记录目录和浏览范围")
    folder = None
    if cmd == "chooseRecordFolder":
        folder = dialogs.folder()
        if folder is None:
            return None
    return api._record_directory.scan(api._opened_records, folder=folder, children=p["children"])


def _archive_token(api, old_name, path):
    entry = (path, _identity(path))
    key = next((t for t, old in api._opened_records.items() if old == entry), None)
    key = key or "archive:" + old_name
    if key in api._opened_records and api._opened_records[key] != entry:
        # Never silently rebind an old opened snapshot to unrelated bytes.
        key = uuid4().hex
    api._opened_records[key] = entry
    return key


def _follow_saved(api, key, entry):
    path, identity = entry
    if path.exists() or path.parent != sessions.home().absolute():
        return entry
    saved = archive.saved_path(sessions.home(), path.name, source_identity=identity)
    if saved is None:
        return entry
    try:
        entry = (saved, _identity(saved))
    except OSError:
        return entry
    api._opened_records[key] = entry
    api._record_directory.entries.pop(key, None)
    return entry


def _registered(api, options):
    key = options.get("opened")
    if key is None:
        name = Path(options["file"]).name
        path = sessions.home() / name
        if not path.exists():
            saved = archive.saved_path(sessions.home(), name)
            if saved is not None:
                options["opened"] = _archive_token(api, name, saved)
                return saved
        return path
    entry = None
    if isinstance(key, str):
        entry = api._opened_records.get(key)
        if entry is None:
            try:
                entry = api._record_directory.lookup(key)
            except FileNotFoundError:
                # Directory.lookup already verified its selected root; only a
                # missing owned source with an exact relocation receipt follows.
                entry = api._record_directory.entries.get(key)
    if entry is None:
        raise ValueError("请从本窗口重新打开这份记录")
    path, identity = _follow_saved(api, key, entry)
    name = options.get("file")
    if path.name != name and archive.saved_path(sessions.home(), name, unchanged=True) != path:
        raise ValueError("请从本窗口重新打开这份记录")
    if not path.is_file() or path.resolve(strict=True) != path or _identity(path) != identity:
        raise ValueError("原记录已移动或更新，请重新打开文件")
    return path


def recordings(api, _cmd, _p):
    records = []
    opened = set()
    moved = {path: name for name, path in archive.saved_locations(sessions.home())}
    for key, entry in reversed(list(api._opened_records.items())):
        path, identity = _follow_saved(api, key, entry)
        if path in opened or (
            path.parent == sessions.home().absolute()
            and not path.exists()
            and path.name in moved.values()
        ):
            # A changed saved target needs a fresh token, not a second stale
            # history row for the old filename.
            continue
        try:
            if _identity(path) != identity:
                raise ValueError
            details = sessions.describe(path)
            if path in moved:
                details.update(archiveOriginal=moved[path])
            records.append(dict(details, opened=key))
        except Exception:
            records.append(dict(file=path.name, opened=key, state="unavailable"))
        opened.add(path)
    for path, name in moved.items():
        if path not in opened:
            try:
                details = sessions.describe(path)
                key = _archive_token(api, name, path)
                records.append(dict(details, opened=key, archiveOriginal=name))
            except Exception:
                records.append(dict(file=path.name, state="unavailable", archiveOriginal=name))
            opened.add(path)
    for path in sorted(sessions.home().glob("*"), reverse=True):
        if path.suffix.lower() != ".vlt":
            continue
        try:
            if path.resolve() not in opened:
                details = sessions.describe(path)
                if archive.can_move(path, sessions.home()):
                    details["opened"] = _archive_token(api, path.name, path.resolve(strict=True))
                records.append(details)
        except Exception:
            records.append(dict(file=path.name, state="unavailable"))
    return records


def import_we1(api, _cmd, _p):
    selected = dialogs.open_files(("WE1 诊断记录 (*.json;*.jsonl;*.ndjson)",), multiple=True)
    if not selected:
        return None
    report = we1_import.import_history(selected, sessions.home())
    api._we1_report = report
    return report


def export_we1_report(api, _cmd, _p):
    if not api._we1_report:
        raise ValueError("本窗口还没有 WE1 导入结果")
    path = dialogs.select_destination("WE1 导入核查.json")
    if path is None:
        return "已取消"
    with staging(path) as temp:
        temp.write_text(
            json.dumps(api._we1_report, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
        )
        if json.loads(temp.read_text(encoding="utf-8")) != api._we1_report:
            raise ValueError("WE1 核查报告回读不符")
        publish(temp, path)
    return "已保存到 " + str(path)


def export_record(api, _cmd, p):
    if int(p["o"].get("limit") or 100) != 100:
        raise ValueError("请先回到 100% 再导出")
    items = [api._items[i] for i in p["ids"]]
    prepare(items, p["o"])
    path = dialogs.select_destination("VoltLab.vlt")
    if path is None:
        return "已取消"
    with staging(path) as temp:
        run = sessions.Session(items, p["o"], 1, folder=temp.parent, destination=temp)
        run.save_analysis()
        sessions.load(temp)
        publish(temp, path)
    return "已保存到 " + str(path)


def _save_source(api, p):
    if not isinstance(p, dict) or not isinstance(p.get("file"), str):
        raise ValueError("请在历史记录中选择一份记录")
    path = _registered(api, p)
    if path.suffix.lower() != ".vlt" or not path.is_file():
        raise ValueError("找不到实验记录")
    return path


def save_record_options(api, _cmd, p):
    path = _save_source(api, dict(p) if isinstance(p, dict) else p)
    run = api._session
    active = run is not None and run.path == path and run.thread.is_alive()
    return dict(canMove=not active and archive.can_move(path, sessions.home()))


def _display_archive(name, path):
    """Keep an explicit saved filename as presentation provenance, not raw identity."""
    if re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]+\.vlt", path.name, re.IGNORECASE):
        return
    name.metadata = dict(name.metadata or {}, 展示归档文件名=path.name)


def save_record_copy(api, cmd, p):
    if not isinstance(p, dict):
        raise ValueError("请在历史记录中选择一份记录")
    p = dict(p)
    path = _save_source(api, p)
    before = _identity(path)
    selected = dialogs.select_destination(path.stem + " 整份记录.vlt")
    if selected is None:
        return
    if before != _identity(path):
        raise ValueError("记录在选择保存位置时发生变化，请刷新历史记录后重试")
    if cmd == "archiveRecord":
        run = api._session
        if run is not None and run.path == path and run.thread.is_alive():
            raise ValueError("当前记录仍在写入，请使用复制另存")
        result = archive.save_as(path, selected, sessions.home())
        if result["moved"]:
            dest = Path(result["path"])
            # Preserve this window's current and directory tokens, so existing
            # cached full/marked data remains attached to the same identity.
            keys = {key for key, entry in api._opened_records.items() if entry == (path, before)}
            keys.update(
                key for key, entry in api._record_directory.entries.items() if entry == (path, before)
            )
            for key in keys:
                api._opened_records[key] = (dest, _identity(dest))
                api._record_directory.entries.pop(key, None)
            key = p.get("opened")
            if key not in keys:
                key = _archive_token(api, path.name, dest)
            # Captured curves are linked by source path AND its final identity;
            # restored curves by the exact opened token. Never match title or
            # sample name: repeated scans can have the same name.
            for name, _ in api._items:
                opened = getattr(name, "_opened_view", None)
                received = getattr(name, "_captured_record", None)
                if (opened and opened[0][0] in keys) or received == (path, before):
                    _display_archive(name, dest)
                    if received == (path, before):
                        name._captured_record = (dest, _identity(dest))
            result.update(opened=key, archiveOriginal=path.name)
        else:
            retention.preserve(path, sessions.home())
        return result
    info = sessions.copy_record(path, selected)
    retention.preserve(path, sessions.home())
    return dict(path=str(selected), **info)


def snapshot(api, _cmd, p):
    if int(p["o"].get("limit") or 100) != 100:
        raise ValueError("请先回到 100% 再保存分析")
    items = [api._items[i] for i in p["ids"]]
    prepare(items, p["o"])
    return sessions.Session(items, p["o"], 1).save_analysis()


def open_record(api, path):
    """Open an explicit desktop selection. Never accept a pathname over the JS bridge."""
    path = Path(path).resolve()
    if path.suffix.lower() != ".vlt" or not path.is_file():
        raise ValueError("找不到实验记录")
    try:
        identity = _identity(path)
        summary = sessions.describe(path)
        key = (
            next((t for t, old in api._opened_records.items() if old == (path, identity)), None)
            or next(
                (t for t, old in api._record_directory.entries.items() if old == (path, identity)), None
            )
            or uuid4().hex
        )
        data = _read(api, path, dict(opened=key))
    except (sqlite3.DatabaseError, TypeError, KeyError, IndexError, OverflowError, RecursionError) as exc:
        raise ValueError("无法读取 VLT 记录，请检查文件是否完整") from exc
    for token, (old, _) in list(api._opened_records.items()):
        if old == path:
            del api._opened_records[token]
    api._opened_records[key] = (path, identity)
    return dict(record=data, item=dict(summary, opened=key), name=path.name)


def restore(api, cmd, p):
    if cmd == "importRecord":
        selected = dialogs.open_files(("VoltLab 记录 (*.vlt)",))
        return open_record(api, selected[0]) if selected else None
    options = dict(p) if isinstance(p, dict) else {"file": p}
    if ("sequenceKey" in options or "sequenceIndex" in options) and (
        cmd != "restore" or options.keys() != {"file", "sequenceKey", "sequenceIndex"}
    ):
        raise ValueError("请从原样品序列重新选择整份记录")
    path = _registered(api, options)
    if path.suffix.lower() != ".vlt" or not path.is_file():
        raise ValueError("找不到实验记录")
    if cmd == "timeline":
        return sessions.timeline(path)
    # A bare-name restore is a supported bridge entry too. Register its
    # actual source before adding curves so another window cannot discard
    # this record merely because no history-list token was supplied.
    key = options.get("opened")
    if key is None:
        source = path.resolve(strict=True)
        entry = (source, _identity(source))
    data = _read(api, path, options)
    if key is None:
        key = next((token for token, old in api._opened_records.items() if old == entry), None)
        if key is None:
            key = uuid4().hex
            api._opened_records[key] = entry
    if key in api._record_directory.entries:
        # Keep timelines accessible after browsing another folder.
        entry = api._record_directory.entries[key]
        for previous, (old, _) in list(api._opened_records.items()):
            if old == path and previous != key:
                del api._opened_records[previous]
        api._opened_records[key] = entry
    return data


def _isolated_values(items, context):
    # A hold and its preceding potential have different units and timestamps.
    # List only actual measurements, preserving the original reference.
    cols = []
    for name, (kind, x, y, _) in items:
        meta = name.metadata or {}
        if (
            meta.get("原码来源") != context["origin"]
            or meta.get("格式") != "VoltLab 样品 USB"
            or name.technique != context["method"]
            or kind not in ("V", "t")
            or not meta.get("通道")
        ):
            raise ValueError("分时读数的通道或来源无效")
        if len(x):
            label = meta["通道"] + " · "
            cols.append([label + "时间 / s", float(x[0])])
            cols.append([label + ("原始电位 / V" if kind == "V" else "电流 / A"), float(y[0])])
            cols.extend([label + k, float(v[0])] for k, v in name.source.items())
    meta = items[0][0].metadata
    return dict(
        single=cols,
        points=sum(len(d[1]) for _, d in items),
        title=str(items[0][0]),
        warning=" · ".join(filter(None, (meta.get("停止阶段"), meta.get("恢复提示")))),
        closed=meta.get("端口关闭") is True and meta.get("退出序列") == "已发送",
    )


def _read(api, path, options):
    items, o, state = sessions.load(
        path, options.get("revision"), options.get("cut", False), single_input=True
    )
    if "sequenceKey" in options:
        from voltlab.workflow.worklist import verify_sample_open

        verify_sample_open(options["sequenceKey"], options["sequenceIndex"], path, items, o, state)
    context = o.get("capture")
    if isinstance(context, dict) and context.get("origin") == we1_data.LIVE:
        counts = [len(data[1]) for _, data in items]
        chosen, present = we1_data.selected(counts, context)
        if not present:
            meta = items[0][0].metadata
            cols = []
            for name, (kind, x, y, _) in items:
                if len(x) == 1:
                    prefix = name.metadata["通道"] + " · "
                    cols.extend(
                        [
                            [prefix + ("设定电位 / V" if kind == "E" else "采样时间 / s"), float(x[0])],
                            [prefix + ("原始电位 / V" if kind == "V" else "电流 / A"), float(y[0])],
                            *[[prefix + k, float(v[0])] for k, v in name.source.items()],
                        ]
                    )
            return dict(
                single=cols,
                title=str(items[0][0]),
                we1=True,
                points=sum(counts),
                warning=meta.get("恢复提示", ""),
                closed=meta.get("端口关闭") is True,
                exitSent=meta.get("退出序列") == "已发送",
            )
        if chosen != context["channel"] and not context["followPhase"]:
            o = raw_view(o)
        o["capture"] = dict(context, channel=present.index(chosen))
        items = [items[i] for i in present]
    if (
        isinstance(context, dict)
        and context.get("origin") in ("sample-usb", "sample-transport-replay")
        and context.get("method") in ("CP", "CPCR", "ISTEP", "BE", "PSA")
        and state != "complete"
        and max(len(d[1]) for _, d in items) == 1
    ):
        return _isolated_values(items, context)
    if any(len(item[1][1]) == 1 for item in items):
        if not all(len(item[1][1]) == 1 for item in items):
            raise ValueError("USB 各通道记录长度不一致")
        name, (kind, x, y, frequency) = items[0]
        meta = name.metadata or {}
        cols = [
            ["设定电位 / V" if kind in ("E", "ZE") else "采样时间 / s", float(x[0])],
            [{"V": "空载输入 / V", "C": "电量 / C"}.get(kind, "电流 / A"), float(y[0])],
        ]
        if kind == "Z" and frequency is not None:
            cols = [["频率 / Hz", float(frequency[0])], ["Z′ / Ω", float(x[0])], ["−Z″ / Ω", float(y[0])]]
        if len(items) > 1:
            cols = cols[:1]
            unit = " / Ω" if kind in ("ZE", "ZT") else " / A"
            expected = group_labels(name.technique, kind)
            if len(expected) != len(items):
                raise ValueError("USB 单点通道数量不符")
            for label, (line, (k, xs, ys, _)) in zip(expected, items, strict=True):
                if (
                    xs[0] != x[0]
                    or line.technique != name.technique
                    or k != kind
                    or (line.metadata or {}).get("通道") != label
                    or (line.metadata or {}).get("开始时间") != meta.get("开始时间")
                ):
                    raise ValueError("多通道读数不属于同一个采样点")
                cols.append([label + unit, float(ys[0])])
        cols.extend([key, float(values[0])] for key, values in name.source.items())
        extra = {}
        if (
            name.technique in ("i-t", "CV", "LSV", "CA", "CC", "STEP")
            and state == "stopped"
            and meta.get("格式") == "VoltLab 样品 USB"
        ):
            from voltlab.workflow.sample_bytes import pending_window

            unfinished = pending_window(meta.get("样品采集核查", {}))
            if unfinished:
                extra["unfinishedBytes"] = len(unfinished)
        return dict(
            single=cols,
            **extra,
            **({"frameRehearsal": True} if meta.get("合成采集帧") is True else {}),
            **({"we1": True} if meta.get("外接阻抗") is True else {}),
            title=str(name),
            warning=meta.get("恢复提示", ""),
            closed=meta.get("端口关闭") is True and meta.get("退出序列") == "已发送",
        )
    for name, _ in items:
        _display_archive(name, path)
    selected = items
    if "capture" in o:
        channel = o["capture"].get("channel") if isinstance(o["capture"], dict) else None
        if type(channel) is not int or not 0 <= channel < len(items):
            raise ValueError("记录中的显示通道无效")
        selected = [items[channel]]
    if state != "complete" or "capture" in o:
        try:
            prepare(selected, deepcopy(o), preview=True)
        except (ValueError, ArithmeticError):
            o = raw_view(o)
    # A full trace and a bookmark can be compared side by side. Reopening
    # either only selects the existing rows, including multi-channel files.
    token = options.get("opened")
    key = (token, options.get("revision") if state == "bookmark" else None)
    ids = []
    if token:
        found = {getattr(name, "_opened_view", None): i for i, (name, _) in enumerate(api._items)}
        if all((key, j) in found for j in range(len(items))):
            ids = [found[key, j] for j in range(len(items))]
            for i in ids:
                _display_archive(api._items[i][0], path)
        else:
            for j, (name, columns) in enumerate(items):
                if state == "bookmark":
                    label = TraceName(f"{name} · 标记 {options['revision']}")
                    label.scan, label.technique = name.scan, name.technique
                    label.source = name.source
                    label.metadata = dict(name.metadata or {}, 标记序号=options["revision"])
                    if getattr(name, "frames", None) is not None:
                        label.frames = name.frames
                    name = label
                    items[j] = (name, columns)
                name._opened_view = (key, j)
    if ids:
        library = api._list()
    else:
        library, ids = api._add(items)
    if "capture" in o:
        ids = [ids[channel]]
    return (library, ids), o, state


def begin(api, _cmd, p):
    if api._session and api._session.thread.is_alive():
        raise ValueError("已有回放")
    items = [api._items[i] for i in p["ids"]]
    o = deepcopy(p["o"])
    o["limit"] = 100
    result = prepare(items, o, preview=True)
    api._bounds = get_bounds(result, o.get("paper"))
    run = sessions.Session(items, o, float(p["seconds"]))
    api._attach_session(run)
    return run.path.name


def revise(api, cmd, p):
    run = api._session
    if not run:
        raise ValueError("没有正在进行的记录")
    if cmd in ("runtimeOrigin", "manualReverse", "manualPause", "operatorStop"):
        keys = {
            "runtimeOrigin": {"record", "revision", "axis"},
            "manualReverse": {"record", "revision", "segment"},
            "manualPause": {"record", "revision", "action"},
            "operatorStop": {"record", "revision", "mode", "value"},
        }
        if (
            not isinstance(run, SampleStream)
            or getattr(api, "_history_of", None) is not None
            or not api._capture.pending
            or not isinstance(p, dict)
            or set(p) != keys[cmd]
            or p["record"] != run.path.name
        ):
            raise ValueError("记录已变更或不在普通样品采集窗口，未修改运行状态")
        if cmd == "runtimeOrigin":
            return run.reset_origin(p["revision"], p["axis"])
        if cmd == "manualPause":
            return run.pause_input(p["revision"], p["action"])
        if cmd == "manualReverse":
            return run.reverse_cv(p["revision"], p["segment"])
        return run.change_stop(p["revision"], p["mode"], p["value"])
    if cmd == "channelLive":
        if (
            not isinstance(run, Stream)
            or not api._capture.pending
            or p.get("record") != run.path.name
            or len(run.items) < 2
            or type(p.get("channel")) is not int
        ):
            raise ValueError("本次接收已结束或通道无效")
        return run.change(run.settings, channel=p["channel"], persist=False)
    if cmd == "pin":
        note = str(p.get("note", "")).strip()
        return run.change(run.settings, note or "数据标记")
    o = deepcopy(p["o"])
    if run is api._batch.run:
        keys = ("sample", "batch", "conditionsFrom")
        if (api._batch.group or {}).get("deviceQueue"):
            keys += ("plannedDeviceCheck", "deviceSequence")
        for k in keys:
            if k in run.settings:
                o[k] = deepcopy(run.settings[k])
    o["limit"] = 100
    if isinstance(run, Stream):
        current, _ = run.snapshot()
        if not current:
            raise ValueError("请在接收到两个完整点后修改分析")
        # prepare resolves display units to numeric units for the current
        # prefix. Preserve the user's automatic selection in the recording
        # so the next prefix (or a full-range reset) can choose independently.
        paper = o.get("paper", {})
        auto = {k for k in ("unit", "voltageUnit", "chargeUnit") if paper.get(k) == "auto"}
        prepare(current, o, preview=True)
        if auto:
            o["paper"].update(dict.fromkeys(auto, "auto"))
        bounds = None
    else:
        # Playback has a known end, so lock bounds to the whole experiment.
        result = prepare(run.items, o, preview=True)
        bounds = get_bounds(result, o.get("paper"))
    seq = run.change(o, persist=False)
    api._bounds = bounds
    return dict(revision=seq, shift=o.get("shift"))


def playback(api, cmd, p):
    run = api._session
    if not run:
        raise ValueError("没有正在进行的记录")
    if cmd == "pause":
        if isinstance(run, (InstrumentStream, We1Stream, SampleStream)):
            raise ValueError("USB 采集不能暂停，请使用停止采集")
        if p:
            run.paused.set()
        else:
            run.paused.clear()
        return
    if cmd == "end":
        run.close()
    streaming = isinstance(run, Stream)
    if streaming:
        items, info, all_items, options = run.view()
        if cmd == "poll" and info["state"] == "running":
            if isinstance(run, SampleStream) and run.program.get("currentScales") and items:
                try:
                    info["scaleView"] = live_current.snapshot(
                        run.program, items[0], info["capture"]["channel"]
                    )
                except (ValueError, TypeError, ArithmeticError, IndexError, KeyError):
                    info["scaleViewIssue"] = "多标度电流图暂不可用"
            try:
                readout = getattr(api, "_live_readout", None)
                if readout is None or readout.record != run.path.name:
                    api._live_readout = readout = live_readout.LiveReadout(run.path.name)
                info["readout"] = readout.values(all_items, info["capture"])
            except Exception:
                # Readout is optional presentation, never a reason to stop a
                # recording. The normal poll retains its own error handling.
                info["readoutIssue"] = "实时读数暂不可用，原始记录继续保存"
        if info["state"] != "running":
            api._stage_figures = None
            channel = (
                options["capture"]["channel"] if run.phased or isinstance(run, We1Stream) else run.channel
            )
            receiving = api._capture.pending
            info["library"] = api._capture.publish(api, all_items, channel, options)
            if receiving and run.path.is_file():
                try:
                    path = run.path.resolve(strict=True)
                    origin = (path, _identity(path))
                    for i in api._capture.ids:
                        api._items[i][0]._captured_record = origin
                except OSError:
                    pass  # A missing archive cannot invalidate displayed data.
            # A finished flow does not imply every planned sample was stored.
            # Use the same persisted evidence as the history browser; failure
            # to read its summary must not conceal a published raw curve.
            if run.path.is_file():
                try:
                    info["recordSummary"] = sessions.describe(run.path)
                except Exception:
                    info["recordSummaryIssue"] = "记录完整性暂无法核对，请在历史记录重试"
    else:
        items, info = run.snapshot()
        if info["state"] != "running" and info["draft"]:
            info["draftOptions"] = deepcopy(run.settings)
    info["record"] = run.path.name
    known = p if isinstance(p, dict) else dict(points=p, revision=0)
    changed = info["points"] != known.get("points") or info["revision"] != known.get("revision")
    if items and cmd == "poll" and (changed or getattr(run, "preview_deferred", False)):
        # Still publish committed counts, live readouts and stop state while
        # a WE1 impedance handshake is in progress. The next poll must redraw
        # even when the caller has already acknowledged the point count.
        if isinstance(run, (InstrumentStream, SampleStream)) and run.defer_preview(info["state"]):
            return info
        o = deepcopy(options if streaming else run.settings)
        try:
            result = prepare(items, o, preview=True)
            bounds = (
                capture_bounds(result, o) if streaming and info["state"] == "running" else api._bounds
            )
            info["frame"] = display(api, result, o, bounds)
            if streaming:
                live_figure.remember(api, run, info, items, result, o, bounds, info["frame"])
        except (ValueError, ArithmeticError, IndexError, np.linalg.LinAlgError) as e:
            info["waiting"] = str(e)
            base = raw_view(o)
            if "library" in info:
                info["library"]["options"] = base
            fallback = prepare(items, base)
            bounds = capture_bounds(fallback, base) if streaming and info["state"] == "running" else None
            info["raw"] = display(api, fallback, base, bounds)
            if streaming:
                live_figure.remember(api, run, info, items, fallback, base, bounds, info["raw"])
    return info


COMMANDS = {
    "recordings": recordings,
    "chooseRecordFolder": record_directory_list,
    "readRecordFolder": record_directory_list,
    "exportRecord": export_record,
    "copyRecord": save_record_copy,
    "archiveRecord": save_record_copy,
    "recordSaveOptions": save_record_options,
    "snapshot": snapshot,
    "restore": restore,
    "timeline": restore,
    "importRecord": restore,
    "importWe1Records": import_we1,
    "exportWe1ImportReport": export_we1_report,
    "begin": begin,
    "configureLive": revise,
    "channelLive": revise,
    "operatorStop": revise,
    "runtimeOrigin": revise,
    "manualReverse": revise,
    "manualPause": revise,
    "pin": revise,
    "poll": playback,
    "pause": playback,
    "end": playback,
}
