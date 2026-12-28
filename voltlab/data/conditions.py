"""Compare recorded conditions across channels without inferring missing values from the UI."""

import json
import math
from numbers import Integral, Real

from voltlab.data.tables import RAW

SOURCE = {
    "格式",
    "方法编号",
    "原厂名称",
    "实验时间",
    "记录时间",
    "来源",
    "数据来源",
    "坐标来源",
    "模拟设置",
    "SHA-256",
    "完整输入块 SHA-256",
    "原始文件",
    "原文件",
    "输入块数",
    "换算字节数",
    "原始字节",
    "每点字节数",
    "核验范围",
    "文件头",
}
FACTS = {
    "方法",
    "通道",
    "每通道点数",
    "有效点数",
    "接收状态",
    "设备结束",
    "溢出点数",
    "恢复提示",
    "恢复状态",
    "未参与计算的尾部 / 字节",
}
ORDER = ("方法", "通道", "每通道点数", "有效点数", "扫速 / mV s⁻¹", "采样间隔 / s", "灵敏度设定 / A V⁻¹")


def scalar(value):
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, Integral):
        return int(value)
    if isinstance(value, Real):
        if not math.isfinite(value):
            raise ValueError("条件中含有无效数值")
        return float(value)
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def fields(item):
    name, (_, x, _, _) = item
    info = dict(getattr(name, "metadata", None) or {})
    if getattr(name, "technique", None):
        info.setdefault("方法", name.technique)
    if getattr(name, "scan", None) is not None:
        info.setdefault("扫速 / mV s⁻¹", name.scan)
    if "有效点数" not in info:
        info.setdefault("每通道点数", len(x))
    return {key: scalar(value) for key, value in info.items()}


def status(first, value):
    if first is None or value is None:
        return "same" if first is value else "missing"
    if isinstance(value, bool) != isinstance(first, bool):
        return "different"
    return "same" if value == first else "different"


def comparison(items):
    if not items:
        raise ValueError("请先选择要核对的数据")
    data = [fields(item) for item in items]
    keys = dict.fromkeys(key for record in data for key in record)
    order = [k for k in ORDER if k in keys] + [k for k in keys if k not in ORDER]
    names = [str(name) for name, _ in items]
    rows = []

    def add(label, group, values):
        marks = [status(values[0], v) for v in values]
        rows.append(
            dict(
                field=label,
                group=group,
                values=values,
                marks=marks,
                changed=any(m != "same" for m in marks),
            )
        )

    add(
        "原始数据列",
        "facts",
        [" · ".join(RAW.get(d[0], (d[0],))) + (" · f/Hz" if d[3] is not None else "") for _, d in items],
    )
    for key in order:
        group = "source" if key in SOURCE else "facts" if key in FACTS else "parameters"
        add(key, group, [r.get(key) for r in data])
    return dict(names=names, rows=rows)
