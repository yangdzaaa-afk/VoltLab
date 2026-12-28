"""Slice every original column and keep acquisition details local to the visible interval."""

import numpy as np

from voltlab.data import TraceName


def visible_name(name, count, *, bookmark=False):
    source = getattr(name, "source", None) or {}
    info = getattr(name, "metadata", None) or {}
    vlrx = info.get("格式") in ("VoltLab 接收记录 VLRX/1", "VoltLab USB")
    partial = vlrx and (bookmark or info.get("有效点数") != count)
    if not partial and (not source or all(len(v) == count for v in source.values())):
        return name
    label = str(name)
    if partial and info.get("恢复提示"):
        label = label.replace(" · 片段", "", 1)
    title = TraceName(label)
    title.scan = name.scan
    title.technique = name.technique
    if getattr(name, "frames", None) is not None:
        title.frames = name.frames[:count]
    title.source = {k: v[:count] for k, v in source.items()}
    if partial:
        info = dict(info)
        for key in ("恢复提示", "完整输入块 SHA-256", "输入块数", "换算字节数"):
            info.pop(key, None)
        if info.get("格式") == "VoltLab USB":
            info.pop("退出序列", None)
            info.pop("端口关闭", None)
            info.pop("启动检查", None)
        if "溢出标志" in title.source:
            info["溢出点数"] = int(np.count_nonzero(title.source["溢出标志"]))
        info.update(接收状态="标记时刻" if bookmark else "已读片段", 有效点数=count)
    title.metadata = info or None
    return title


def quality_notes(name):
    """Data quality follows the same input columns as the figure and the exported workbook."""
    info = getattr(name, "metadata", None) or {}
    if info.get("格式") == "VoltLab USB":
        yield f"{name} · {info.get('电位说明', '空载输入，不是样品电位。')}"
    if info.get("格式") not in ("VoltLab 接收记录 VLRX/1", "VoltLab USB"):
        return
    flags = (getattr(name, "source", None) or {}).get("溢出标志")
    if flags is not None:
        count = np.count_nonzero(flags)
        if count:
            first = int(np.argmax(flags != 0)) + 1
            yield f"{name} · 量程溢出 {count} 点，首个在第 {first} 点。保留原值，峰高、积分和拟合可能受影响。"
    if info.get("恢复提示"):
        yield f"{name} · 接收中断 · {info['恢复提示']}。仅分析已保存的完整点。"
