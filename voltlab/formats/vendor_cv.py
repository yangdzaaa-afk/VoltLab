"""Narrow CHI660E CV text-exchange contract; never synthesize a native BIN.

The source's recorded raw axis must reproduce exactly under the known 21.02
implicit BIN sweep. Metadata is evidence, not a form for guessing settings.
"""

import math
import re
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from voltlab.formats.chi_archive import sweep

MONTHS = "January February March April May June July August September October November December".split()
MONTH_NUMBER = {alias.lower(): i for i, month in enumerate(MONTHS, 1) for alias in (month, month[:3])}


# 21.02 uses "Sept." (0xC3F02C), in addition to common Sep./September.
MONTH_NUMBER["sept"] = 9

# Keep original/English parameter spellings separate from display units.
PARAMETERS = {
    "initial": ("起始电位 / V", "Init E (V)"),
    "high": ("上限电位 / V", "High E (V)"),
    "low": ("下限电位 / V", "Low E (V)"),
    "step": ("电位间隔 / V", "Sample Interval (V)", "Sample Int. (V)"),
    "segments": ("扫描段数", "Segment", "Sweep Segments"),
    "quiet": ("静置时间 / s", "Quiet Time (sec)"),
    "sens": ("灵敏度设定 / A V⁻¹", "Sensitivity (A/V)", "灵敏度 / (A/V)"),
}


def number(value):
    if type(value) is bool:
        raise ValueError
    result = float(value)
    if not math.isfinite(result):
        raise ValueError
    return result


def agreed(info, labels, *, factor=None, extra=()):
    values = []
    for label in labels:
        if label in info:
            try:
                value = number(info[label])
            except (ValueError, TypeError, OverflowError):
                raise ValueError("无效的原始实验参数：" + label) from None
            values.append(value / factor.get(label, 1) if factor else value)
    for value in extra:
        if value is not None:
            try:
                values.append(number(value))
            except (ValueError, TypeError, OverflowError):
                raise ValueError("无效的原始实验参数：" + labels[0]) from None
    if not values:
        raise ValueError("缺少原始实验参数：" + labels[0])
    if any(not math.isclose(value, values[0], rel_tol=2e-7, abs_tol=0) for value in values):
        raise ValueError("原始实验参数存在冲突：" + labels[0])
    return values[0]


def direction(info):
    values = []
    for label in ("起扫方向", "Initial Scan", "Init P/N"):
        if label not in info:
            continue
        key = str(info[label]).strip().lower()
        if key not in ("正向", "负向", "positive", "negative", "pos.", "neg.", "p", "n"):
            raise ValueError("原始起扫方向无效")
        values.append(key in ("正向", "positive", "pos.", "p"))
    if not values or len(set(values)) != 1:
        raise ValueError("缺少或冲突的原始起扫方向")
    return values[0]


def acquisition_time(info):
    text = info.get("实验时间") or info.get("开始时间")
    if type(text) is not str:
        raise ValueError("缺少原始实验时间")
    try:
        date = datetime.fromisoformat(text)
    except ValueError:
        # Locale-independent English month abbreviations in CHI exports.
        match = re.fullmatch(
            r"([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(\d{4})\s+(\d{1,2}):(\d\d):(\d\d)", text
        )
        if not match or match[1].lower() not in MONTH_NUMBER:
            raise ValueError("原始实验时间格式未核验") from None
        month, day, year, hour, minute, second = match.groups()
        try:
            date = datetime(
                int(year), MONTH_NUMBER[month.lower()], int(day), int(hour), int(minute), int(second)
            )
        except ValueError:
            raise ValueError("原始实验时间无效") from None
    if not 1990 <= date.year <= 2100:
        raise ValueError("原始实验时间超出范围")
    return date


@dataclass(frozen=True)
class CV:
    date: datetime
    initial: float
    high: float
    low: float
    step: float
    segments: int
    quiet: float
    sens: float
    rate: float
    positive: bool
    final: float | None
    x: np.ndarray
    y: np.ndarray
    warning: str


def checked(item):
    name, (kind, x, y, f) = item
    info = getattr(name, "metadata", None) or {}
    if getattr(name, "technique", None) != "CV" or kind != "E" or f is not None:
        raise ValueError("仅支持已有原始双列 CV 的 CHI TXT 交换；其他方法尚未核验")
    if info.get("方法") not in (None, "CV"):
        raise ValueError("原始方法标识冲突")
    if info.get("通道") or info.get("恢复提示") or info.get("数据范围") == "导出片段":
        raise ValueError("仅支持完整的单通道 CV，不输出恢复、分段或截断数据")
    if info.get("接收状态") not in (None, "complete"):
        raise ValueError("仅支持已结束的完整 CV，不能输出正在接收或停止的记录")
    if info.get("原厂交换附加设置"):
        raise ValueError("原始文件含额外设置或处理，不能用普通 CV 模板替换")
    if info.get("内置电阻") or "外接模拟电解池" in info:
        raise ValueError("诊断/模拟电解池记录不能伪装为一般 CV 原厂实验文件")
    if info.get("核验范围") or info.get("未参与计算的尾部 / 字节"):
        raise ValueError("当前 CV 原厂布局含未核验字段或附件，不能推定完整的原厂交换")
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    if (
        x.ndim != 1
        or x.shape != y.shape
        or not 2 <= len(x) <= 1_000_000
        or not np.isfinite(x).all()
        or not np.isfinite(y).all()
    ):
        raise ValueError("CV 原始坐标、电流或点数无效")
    for label in ("每通道点数", "计划点数", "有效点数", "已记录点数"):
        if label in info:
            try:
                same = number(info[label]) == len(x)
            except (ValueError, TypeError, OverflowError):
                same = False
            if not same:
                raise ValueError("CV 记录点数与原始参数不符：" + label)
    values = {key: agreed(info, labels) for key, labels in PARAMETERS.items()}
    raw_scan = getattr(name, "scan", None)
    try:
        scan = None if raw_scan is None else number(raw_scan) / 1000
    except (TypeError, ValueError, OverflowError):
        raise ValueError("无效的原始扫速") from None
    rate = agreed(
        info,
        ("扫速 / mV s⁻¹", "Scan Rate (V/s)", "Scan Rate (mV/s)"),
        factor={"扫速 / mV s⁻¹": 1000, "Scan Rate (mV/s)": 1000},
        extra=(scan,),
    )
    up = direction(info)
    start, high, low, step, segments, quiet, sens = (values[k] for k in PARAMETERS)
    if (
        not -10 <= low < high <= 10
        or high - low < 0.01
        or not low <= start <= high
        or not 0.0001 <= step <= 0.064
        or not 1 <= segments <= 1_000_000
        or not segments.is_integer()
        or not 1e-6 <= rate <= 20_000
        or not 0 <= quiet <= 100_000
        or not 1e-12 <= sens <= 0.1
    ):
        raise ValueError("原始 CV 参数超出已核验范围")
    # A final partial segment cannot be represented by this implicit layout.
    end_fields = ("终止电位设定 / V", "Final E (V)")
    final = agreed(info, end_fields) if any(k in info for k in end_fields) else None
    if final is not None and not -10 <= final <= 10:
        raise ValueError("原始终止电位设定超出范围")
    # The 21.02 full-cycle implicit reader uses only the initial/boundaries,
    # direction and segment count; its unused final slot is not an assertion.
    p = [start, final or 0.0, high, low, rate, step, int(up), segments, step]
    try:
        expected = sweep("CV", p, len(x))
    except ValueError as exc:
        raise ValueError("CV 原始轴与原厂扫描参数不符：" + str(exc)) from None
    if not np.allclose(x, expected, rtol=0, atol=1e-9):
        raise ValueError("CV 原始轴不能按原厂 21.02 隐式坐标重建，拒绝导出")
    with np.errstate(over="ignore", under="ignore", invalid="ignore"):
        narrow = y.astype(np.float32)
    if not np.isfinite(narrow).all() or np.any((y != 0) & (narrow == 0)):
        raise ValueError("电流超出原厂 BIN 单精度可表示范围")
    warning = (
        "仅导出原始 V/A 数值，未作 RHE、面积、iR、符号或视图裁切处理。"
        "原厂 BIN 电流为单精度，参比等扩展条件和完整原始记录须保留 VLT。"
    )
    if getattr(name, "source", None):
        warning += " 额外源列（原码等）不会写入原厂双列 TXT；保留 VLT。"
    if info.get("电流方向"):
        warning += " 电流仍按源记录保存，请核对原厂读取时的正负方向设置。"
    else:
        warning += " 未记录原始电流正方向；仅保留数值，请核对原厂正负方向设置。"
    return CV(
        acquisition_time(info),
        start,
        high,
        low,
        step,
        int(segments),
        quiet,
        sens,
        rate,
        up,
        final,
        x,
        y,
        warning,
    )
