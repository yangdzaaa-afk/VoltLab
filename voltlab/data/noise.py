"""Statistics for one ECN block. No cross-file pairing, interpolation or smoothing."""

import numpy as np

CURRENT = "同步电流噪声 / A"
VOLTAGE = "同步电压噪声 / V"
PAIRED = "同一数据块的电流和电压"


def pair(items):
    """Call only on the output of ONE decoded block, never on a library."""
    if len(items) != 2 or any(getattr(n, "technique", None) != "ECN" for n, _ in items):
        return items
    by_kind = {d[0]: (n, d) for n, d in items}
    if set(by_kind) != {"t", "U"}:
        return items
    i, (_, ti, current, _) = by_kind["t"]
    u, (_, tu, voltage, _) = by_kind["U"]
    if ti is not tu and not np.array_equal(ti, tu):
        return items
    if len(ti) != len(current) or len(ti) != len(voltage):
        return items
    if VOLTAGE in (i.source or {}) or CURRENT in (u.source or {}):
        return items
    for name, key, other in ((i, VOLTAGE, voltage), (u, CURRENT, current)):
        name.source = {**(name.source or {}), key: other}
        name.metadata = {**(name.metadata or {}), "ECN 同步": PAIRED}
    return items


def _channel(values, relative, variance):
    mean = float(np.mean(values))
    delta = values - mean
    span = float(np.ptp(values))
    n = len(values)
    magnitude = float(np.max(np.abs(values)))
    threshold = magnitude * 16 * np.finfo(float).eps

    def deviation(v):
        # Avoid a nonzero denominator caused by roundoff on a constant trace.
        s = float(np.sqrt(np.sum(v * v) / (n - 1)))
        return s if s > threshold else 0.0

    sigma = deviation(delta)
    residual = None
    if n >= 3 and variance > 0:
        slope = float(np.sum(delta * relative) / variance)
        residual = deviation(delta - slope * relative)
    return dict(mean=mean, span=span, sigma=sigma, detrended=residual)


def statistics(items, window=None):
    if len(items) != 1:
        return None
    name, (kind, x, y, _) = items[0]
    if getattr(name, "technique", None) != "ECN" or kind not in ("t", "U") or len(x) < 2:
        return None
    src = name.source or {}
    meta = name.metadata or {}
    signals = {"i" if kind == "t" else "u": y}
    paired = meta.get("ECN 同步") == PAIRED
    if paired:
        other = src.get(VOLTAGE if kind == "t" else CURRENT)
        if other is not None and len(other) == len(x):
            signals["u" if kind == "t" else "i"] = other
    t = np.asarray(x, dtype=float)
    overflow = src.get("溢出标志")
    result = dict(
        n=len(t), paired=len(signals) == 2, series={}, ratio=None, detrendedRatio=None, issue=""
    )
    if meta.get("断夹电流输入") is True:
        result["detached"] = True
    if (
        not np.all(np.isfinite(t))
        or not np.all(np.diff(t) > 0)
        or any(np.shape(z) != t.shape or not np.isfinite(z).all() for z in signals.values())
    ):
        return dict(result, issue="请检查时间是否逐点递增、两路读数是否完整。")
    if overflow is not None and np.shape(overflow) != t.shape:
        return dict(result, issue="溢出标志与原始点数不一致。")
    if window is not None:
        lo, hi = window
        section = slice(t.searchsorted(lo), t.searchsorted(hi, side="right"))
        t = t[section]
        result.update(n=len(t), window=[float(lo), float(hi)])
        if len(t) < 2:
            return dict(result, issue="区间内不足两个实收点，噪声统计不插值。")
        signals = {key: v[section] for key, v in signals.items()}
        if overflow is not None:
            overflow = overflow[section]
    if (overflow is not None and np.any(overflow)) or (overflow is None and meta.get("溢出点数")):
        return dict(result, issue="当前片段含溢出点，暂停计算噪声统计。")
    try:
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            relative = t - t[0]
            relative -= np.mean(relative)
            variance = float(np.sum(relative * relative))
            series = {
                key: _channel(np.asarray(v, dtype=float), relative, variance)
                for key, v in signals.items()
            }
            result["series"] = series
            if result["paired"]:
                for field, label in (("sigma", "ratio"), ("detrended", "detrendedRatio")):
                    if series["i"][field] and series["u"][field] is not None:
                        value = series["u"][field] / series["i"][field]
                        if np.isfinite(value):
                            result[label] = value
    except (ArithmeticError, ValueError):
        return dict(
            result, series={}, ratio=None, detrendedRatio=None, issue="数据超出噪声统计的数值范围。"
        )
    return result
