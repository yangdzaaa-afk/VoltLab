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
    "原始来源 SHA-256",
    "原始曲线名称",
    "完整输入块 SHA-256",
    "原始文件",
    "原文件",
    "展示归档文件名",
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
RECORDED = "recorded"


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
        elif all(v is not None for v in offsets):
            settings["basis"] = RECORDED
            reference_warnings.append("按各曲线已记录的参比分别换算到 RHE；已是 RHE 的曲线不再平移。")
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
        elif all(a is not None for a in areas):
            settings["area"] = RECORDED
            warnings.append("各曲线按各自已记录的电极面积归一化，轴单位一致。")
        else:
            warnings.append("存在未记录的电极面积；显示绝对电流，不自动归一化。")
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
    elif basis == RECORDED and kind in POTENTIAL:
        if any(v[1] is None for v in values):
            raise ValueError("存在未确认参比，请补齐各记录参比或统一显示原始电位")
        checks.append("按各曲线已记录的参比分别换算到 RHE。")
    elif original:
        # An unconverted view of heterogeneous or already converted source
        # scales must never masquerade as a single common raw reference.
        heterogeneous = len(items) > 1 and default["settings"]["basis"] in ("original", RECORDED)
        if heterogeneous:
            checks.append("按原始电位叠图，各记录参比可能不同，不能视为同一电位基准。")
        original = heterogeneous or any(v[0].get("basis") == "rhe" for v in values)

    if kind in DENSITY:
        area = options.get("area")
        if area == RECORDED:
            if any(v[2] is None for v in values):
                raise ValueError("存在未记录面积，请补齐各曲线面积或查看绝对电流")
            checks.append("各曲线按各自已记录的电极面积归一化。")
        elif area not in ("", None):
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


def _finite(value, label):
    if value in ("", None):
        return 0.0
    try:
        if isinstance(value, bool):
            raise ValueError
        result = float(value)
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f"{label}需为有效数值") from None
    if not math.isfinite(result):
        raise ValueError(f"{label}需为有限数值")
    return result


def recorded_transforms(items, options):
    """Build actual transforms exclusively from verified source metadata.

    The transform list in a report is provenance, not an input capability.
    Recompute it on every render, export and restore from the source conditions.
    """
    options.pop("conditionTransforms", None)
    potential = options.get("basis") == RECORDED
    density = options.get("area") == RECORDED
    kind = items[0][1][0]
    mode = options.get("mode", "raw")
    values = [measured(getattr(name, "metadata", None) or {}) for name, _ in items]
    if mode == "cap" and (
        potential or density or options.get("conditionMode") in ("recorded", "confirmed", "saved")
    ):
        known_areas = [v[2] for v in values if v[2] is not None]
        if known_areas and not _same(known_areas):
            raise ValueError("各 CV 的已记录面积不同，不能合并拟合一个 Cdl/ECSA；请选择同一电极")
    if not potential and not density:
        return None
    if (kind not in POTENTIAL and potential) or (kind not in DENSITY and density):
        raise ValueError("该坐标类型不支持按记录换算")
    if mode not in ("raw", "cap") or options.get("recipe") or _finite(options.get("r"), "iR 电阻"):
        raise ValueError(
            "按各记录换算暂适用于原始叠图和同面积 Cdl/ECSA；其他分析或 iR 请分别选择曲线处理"
        )
    if potential and any(v[1] is None for v in values):
        raise ValueError("存在未确认的参比，请补齐条件或显示原始电位")
    if density and any(v[2] is None for v in values):
        raise ValueError("存在未记录面积，请补齐面积或显示绝对电流")
    area = None if density else _finite(options.get("area"), "面积")
    shift = None if potential else _finite(options.get("shift"), "参比偏移")
    if area is not None and area < 0:
        raise ValueError("面积需为正")
    rhe = potential or bool(options.get("shift"))
    result = [(a if density else area, offset if potential else shift) for _, offset, a in values]
    details = [
        dict(
            trace=str(name),
            sourceBasis=source.get("basis", "original"),
            shiftV=offset if rhe else None,
            areaCm2=a or None,
        )
        for (name, _), (source, _, _), (a, offset) in zip(items, values, result, strict=True)
    ]
    options["conditionTransforms"] = details
    return dict(rhe=rhe, values=result, details=details)
