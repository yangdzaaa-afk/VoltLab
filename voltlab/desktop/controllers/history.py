"""Snapshot, restore, replay controls and revision-aware incremental previews."""

from copy import deepcopy
from pathlib import Path

import numpy as np

from voltlab.desktop import dialogs
from voltlab.reporting.paper import get_bounds
from voltlab.reporting.preview import frame
from voltlab.workflow import sessions
from voltlab.workflow.components import group_labels
from voltlab.workflow.instrument import InstrumentStream
from voltlab.workflow.pipeline import prepare, raw_view
from voltlab.workflow.streaming import Stream


def recordings(_api, _cmd, _p):
    records = []
    for path in sorted(sessions.home().glob("*.vlt"), reverse=True):
        try:
            records.append(sessions.describe(path))
        except Exception:
            records.append(dict(file=path.name, state="unavailable"))
    return records


def export_record(api, _cmd, p):
    if int(p["o"].get("limit") or 100) != 100:
        raise ValueError("请先回到 100% 再导出")
    items = [api._items[i] for i in p["ids"]]
    prepare(items, p["o"])
    path = dialogs.select_destination("VoltLab.vlt")
    if path is None:
        return "已取消"
    if path.exists():
        raise FileExistsError
    run = sessions.Session(items, p["o"], 1, folder=path.parent, destination=path)
    run.save_analysis()
    return "已保存到 " + str(path)


def snapshot(api, _cmd, p):
    if int(p["o"].get("limit") or 100) != 100:
        raise ValueError("请先回到 100% 再保存分析")
    items = [api._items[i] for i in p["ids"]]
    prepare(items, p["o"])
    return sessions.Session(items, p["o"], 1).save_analysis()


def restore(api, cmd, p):
    if cmd == "importRecord":
        selected = dialogs.open_files(("VoltLab 记录 (*.vlt)",))
        if not selected:
            return
        path = Path(selected[0])
        options = {}
    else:
        options = p if isinstance(p, dict) else {"file": p}
        path = sessions.home() / Path(options["file"]).name
    if path.suffix.lower() != ".vlt" or not path.is_file():
        raise ValueError("找不到实验记录")
    if cmd == "timeline":
        return sessions.timeline(path)
    items, o, state = sessions.load(
        path, options.get("revision"), options.get("cut", False), single_input=True
    )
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
        return dict(
            single=cols,
            title=str(name),
            warning=meta.get("恢复提示", ""),
            closed=meta.get("端口关闭") is True and meta.get("退出序列") == "已发送",
        )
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
    api._session = sessions.Session(items, o, float(p["seconds"]))
    api._session.start()
    return api._session.path.name


def revise(api, cmd, p):
    run = api._session
    if not run:
        raise ValueError("没有正在进行的记录")
    if cmd == "channelLive":
        if (
            not isinstance(run, Stream)
            or not api._capture.pending
            or p.get("record") != run.path.name
            or len(run.items) < 2
            or type(p.get("channel")) is not int
        ):
            raise ValueError("本次接收已结束或通道无效")
        return run.change(run.settings, channel=p["channel"])
    if cmd == "pin":
        note = str(p.get("note", "")).strip()
        return run.change(run.settings, note or "数据标记")
    o = deepcopy(p["o"])
    if run is api._batch.run:
        for k in ("sample", "batch", "conditionsFrom"):
            if k in run.settings:
                o[k] = deepcopy(run.settings[k])
    o["limit"] = 100
    if isinstance(run, Stream):
        current, _ = run.snapshot()
        if not current:
            raise ValueError("请在接收到两个完整点后修改分析")
        prepare(current, o, preview=True)
        bounds = None
    else:
        # Playback has a known end, so lock bounds to the whole experiment.
        result = prepare(run.items, o, preview=True)
        bounds = get_bounds(result, o.get("paper"))
    seq = run.change(o)
    api._bounds = bounds
    return dict(revision=seq, shift=o.get("shift"))


def playback(api, cmd, p):
    run = api._session
    if not run:
        raise ValueError("没有正在进行的记录")
    if cmd == "pause":
        if isinstance(run, InstrumentStream):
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
        if info["state"] != "running":
            info["library"] = api._capture.publish(api, all_items, run.channel, options)
    else:
        items, info = run.snapshot()
    info["record"] = run.path.name
    known = p if isinstance(p, dict) else dict(points=p, revision=0)
    changed = info["points"] != known.get("points") or info["revision"] != known.get("revision")
    if items and changed and cmd == "poll":
        o = deepcopy(options if streaming else run.settings)
        try:
            result = prepare(items, o, preview=True)
            info["frame"] = frame(result, o, api._bounds)
            api._chart = (result[1], info["frame"][-1])
        except (ValueError, ArithmeticError, IndexError, np.linalg.LinAlgError) as e:
            info["waiting"] = str(e)
            base = raw_view(o)
            if "library" in info:
                info["library"]["options"] = base
            fallback = prepare(items, base)
            info["raw"] = frame(fallback, base)
            api._chart = (fallback[1], info["raw"][-1])
    return info


COMMANDS = {
    "recordings": recordings,
    "exportRecord": export_record,
    "snapshot": snapshot,
    "restore": restore,
    "timeline": restore,
    "importRecord": restore,
    "begin": begin,
    "configureLive": revise,
    "channelLive": revise,
    "pin": revise,
    "poll": playback,
    "pause": playback,
    "end": playback,
}
