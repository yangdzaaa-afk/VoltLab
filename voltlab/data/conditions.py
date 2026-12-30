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
    return dict(names=names, rows=rows, plot=analysis_defaults(items))


MEASURED = "测量条件"
POTENTIAL = frozenset(("E", "V", "ZE"))
DENSITY = frozenset(("E", "t"))


def measured(info):
    """Read only an explicit, source-bound basis/area. Invalid or absent is unknown."""
    from voltlab.data.reference import reference

    source = info.get(MEASURED)
    if not isinstance(source, dict):
        return {}, None, None
    basis = source.get("basis")
    ref = source.get("ref")
    if basis == "raw" and isinstance(ref, dict):
        try:
            required = (
                ("offset",)
                if ref.get("kind") == "total"
                else ("temp", "ph", "offset")
                if ref.get("kind") == "she"
                else ("temp", "ph")
            )
            if not all(type(ref.get(k)) in (str, int, float) for k in required):
                raise ValueError("无效参比")
            offset = reference(ref)
            potential = dict(basis="raw", ref=dict(ref))
        except (ValueError, KeyError, TypeError, OverflowError):
            potential, offset = {}, None
    elif basis == "rhe":
        potential, offset = dict(basis="rhe"), 0.0
    else:
        potential, offset = {}, None
    area = source.get("area")
    try:
        if isinstance(area, bool):
            raise ValueError
        area = float(area)
        if not math.isfinite(area) or area <= 0:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        area = None
    return potential, offset, area


def _same(values):
    return all(v is not None for v in values) and all(
        math.isclose(v, values[0], rel_tol=1e-12, abs_tol=1e-12) for v in values
    )


def analysis_defaults(items):
    """One common transformation is safe only if every selected source supports it."""
    kind = items[0][1][0]
    values = [measured(getattr(name, "metadata", None) or {}) for name, _ in items]
    settings = dict(basis="raw", area="")
    warnings = []
    reference_warnings = []
    if kind in POTENTIAL:
        bases = [v[0].get("basis") for v in values]
        offsets = [v[1] for v in values]
        if all(b == "rhe" for b in bases):
            settings["basis"] = "rhe"
        elif all(b == "raw" for b in bases) and _same(offsets):
            settings.update(values[0][0])
        else:
            settings["basis"] = "original"
            reason = "存在缺失的参比条件" if None in bases else "参比标度或偏移不同"
            reference_warnings.append(reason + "；显示原始电位，不自动换算 RHE。")
            if len(items) > 1:
                reference_warnings.append(
                    "原始电位叠图不代表各曲线的参比相同，请核对各来源条件后再定量比较。"
                )
    if kind in DENSITY:
        areas = [v[2] for v in values]
        if _same(areas):
            settings["area"] = str(areas[0])
        else:
            reason = "存在未记录的电极面积" if None in areas else "电极面积不同"
            warnings.append(reason + "；显示绝对电流，不自动归一化。")
    return dict(
        settings=settings, warnings=[*reference_warnings, *warnings], referenceWarnings=reference_warnings
    )


def analysis_conditions(items, options):
    """Resolve analysis context, leaving all raw arrays and recorded conditions intact.

    Legacy scripted callers without a conditionMode retain their explicit options.
    A fresh UI selection gets only independently recorded common conditions.
    Manually confirmed common values may fill missing records, not overwrite known
    heterogeneous values across an overlay.
    """
    from voltlab.data.reference import reference

    mode = options.get("conditionMode")
    if mode not in ("recorded", "confirmed", "saved"):
        return [], False
    default = analysis_defaults(items)
    if mode == "recorded":
        options.pop("ref", None)
        options.update(default["settings"])
        return default["warnings"], bool(
            len(items) > 1 and options["basis"] == "original" and items[0][1][0] in POTENTIAL
        )

    kind = items[0][1][0]
    values = [measured(getattr(name, "metadata", None) or {}) for name, _ in items]
    checks = []
    basis = options.get("basis")
    original = kind in POTENTIAL and basis == "original"
    # A saved analysis is evidence of an explicit analytical choice, but not
    # of acquisition metadata. It cannot convert incompatible known scales.
    if kind in POTENTIAL and basis in ("raw", "rhe"):
        bases = [v[0].get("basis") for v in values]
        if basis == "rhe":
            if "raw" in bases:
                raise ValueError("记录含原始参比电位，不能直接标为 RHE；请单独换算或保留原始电位")
        else:
            ref = options.get("ref")
            if not isinstance(ref, dict) or not ref.get("kind"):
                raise ValueError("请为当前选中曲线确认参比、pH 和温度，或选择原始电位")
            offset = reference(ref)
            if "rhe" in bases:
                raise ValueError("记录中已有 RHE 电位，不能再次换算；请单独查看或保留原始电位")
            if len(items) > 1 and any(
                v[1] is not None and not math.isclose(v[1], offset, rel_tol=1e-12, abs_tol=1e-12)
                for v in values
            ):
                raise ValueError("各记录的参比偏移并不相同；不能套用共同偏移，请单独换算或保留原始电位")
        if None in bases:
            checks.append("当前分析使用已确认的参比标度；原始记录中缺失的条件未被补写。")
    elif original:
        # If the sources are known to be already in RHE, or cannot be
        # compared, an unchanged display must not be labelled raw reference.
        checks.extend(default["referenceWarnings"])
        original = any(v[0].get("basis") == "rhe" for v in values) or (
            len(items) > 1 and default["settings"]["basis"] == "original"
        )

    if kind in DENSITY:
        area = options.get("area")
        if area not in ("", None):
            try:
                area = float(area)
                if not math.isfinite(area) or area <= 0:
                    raise ValueError
            except (TypeError, ValueError, OverflowError):
                raise ValueError("请填写正的电极面积，或留空查看绝对电流") from None
            if len(items) > 1 and any(
                v[2] is not None and not math.isclose(v[2], area, rel_tol=1e-12, abs_tol=1e-12)
                for v in values
            ):
                raise ValueError("所选曲线记录的电极面积不同；请分别归一化或留空查看绝对电流")
            if any(v[2] is None for v in values):
                checks.append("电流密度使用当前已确认的面积，未补写原始数据文件。")
        elif len(items) > 1 and not _same([v[2] for v in values]):
            checks.append("面积缺失或不同，叠图使用绝对电流。")
    return list(dict.fromkeys(checks)), original
