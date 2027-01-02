"""Exact per-decade editor values, from 100 kHz–1 MHz down to 10–100 µHz.

A single value preserves earlier plans and record layouts. Only an explicit
11-column density table can omit decades. Never expand a single zero into an
empty run or coerce non-integral counts into integers.
"""

from decimal import Decimal, InvalidOperation

WIDTHS = {"ppd": 11, "avgHigh": 3, "avgLow": 3}
LABELS = {"ppd": "每十倍频点数", "avgHigh": "高频平均因子", "avgLow": "中频平均数"}


def require_single(mode):
    """21.02: dialog 826 control 202. The former ft token also drove this path."""
    if mode == "multisine":
        raise ValueError("当前无法执行 IMP 多频傅里叶测量，已保留原方案设置")
    if mode == "galv":
        raise ValueError("当前无法执行 IMP 恒流高频测量，已保留原方案设置")
    if mode not in ("single", "ft"):
        raise ValueError("请核对 IMP 高频测量方式")


def parse(key, raw):
    parts = str(raw).replace("，", ",").split(",")
    many = len(parts) != 1
    if many and len(parts) != WIDTHS[key]:
        raise ValueError(f"{LABELS[key]}需填一个共用值或从高到低的 {WIDTHS[key]} 个分段值")
    lo, hi = {"ppd": (0 if many else 1, 100), "avgHigh": (Decimal("0.1"), 4), "avgLow": (1, 256)}[key]
    values = []
    for i, s in enumerate(parts):
        try:
            n = Decimal(s.strip())
        except InvalidOperation:
            n = Decimal("NaN")
        # Old flat avgLow means an integer count. The explicit per-decade
        # editor in 21.02 instead has three float input boxes in this group.
        integral = key == "ppd" or key == "avgLow" and not many
        if not n.is_finite() or not lo <= n <= hi or integral and n != n.to_integral_value():
            suffix = f"第 {i + 1} 档" if many else ""
            raise ValueError(
                f"{LABELS[key]}{suffix}应为 {lo} 至 {hi} 的" + ("整数" if integral else "数值")
            )
        values.append(int(n) if integral else float(n))
    if not any(values):
        raise ValueError("不能跳过全部扫频频段")
    return tuple(values) if many else values[0]


def expand(value, width):
    if isinstance(value, (tuple, list)):
        if len(value) != width:
            raise ValueError("阻抗扫频分段数不符")
        return tuple(value)
    return (value,) * width


def density_ok(value):
    if type(value) is int:
        return 1 <= value <= 100
    return (
        isinstance(value, tuple)
        and len(value) == 11
        and any(value)
        and all(type(n) is int and 0 <= n <= 100 for n in value)
    )


def sensitivity_codes(raw):
    """Return an exact relay decade or one code per receiver, high to low."""
    if isinstance(raw, (list, tuple)):
        parts = list(raw)
        if len(parts) != 11:
            raise ValueError("扫频分档需要 11 个灵敏度")
    else:
        parts = str(raw).replace("，", ",").split(",")
        if len(parts) not in (1, 11):
            raise ValueError("扫频灵敏度需填一个共用值或从高到低的 11 个分段值")
    codes = []
    scales = {Decimal(10) ** -i: i for i in range(1, 13)}
    for i, item in enumerate(parts):
        try:
            scale = Decimal(str(item).strip())
        except InvalidOperation:
            scale = Decimal("NaN")
        if not scale.is_finite() or scale not in scales:
            which = f"第 {i + 1} 段" if len(parts) > 1 else ""
            raise ValueError(f"扫频{which}手动灵敏度须选 1e-1 至 1e-12 A/V 的整十倍档位")
        codes.append(scales[scale])
    return tuple(codes) if len(codes) > 1 else codes[0]


def sensitivity_values(raw):
    codes = sensitivity_codes(raw)
    return tuple(10.0**-i for i in codes) if isinstance(codes, tuple) else 10.0**-codes
