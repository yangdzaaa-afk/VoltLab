"""Instrument checks have their own voltage scale, separate from sample chemistry."""

import numpy as np


def internal(name):
    return (getattr(name, "metadata", None) or {}).get("内置电阻") is True


def guard(items, options):
    marked = [internal(n) for n, _ in items]
    if not any(marked):
        return False
    if not all(marked):
        raise ValueError("请分开选择内置电阻测试和样品数据，二者使用不同电位基准")
    options.update(shift="", area="", r="", currentSign="record")
    options.pop("ref", None)
    options.pop("conditionsFrom", None)
    options.pop("basis", None)
    return True


def statistics(items):
    """Always computed on the currently visible raw prefix, never a smoothed trace."""
    if len(items) != 1:
        return {"traces": len(items)}
    name, (kind, x, y, _) = items[0]
    meta = name.metadata
    result = dict(
        traces=1,
        method=name.technique,
        n=len(x),
        state=meta.get("接收状态"),
        start=meta.get("起始电位 / mV"),
        rate=meta.get("扫速 / (mV/s)"),
        width=meta.get("扫描范围 / mV"),
        step=meta.get("采样间隔 / s"),
        target=meta.get("连接位置"),
    )
    if not len(x) or meta.get("溢出点数") or not np.all(np.isfinite(y)) or not np.all(np.isfinite(x)):
        return result
    levels = meta.get("阶跃序列 / mV")
    if name.technique in ("CA", "CC") and levels and meta.get("每段点数") == 100:
        phase = (len(x) - 1) // 100
        if phase < len(levels):
            values = y if kind == "t" else name.source.get("电流 / A")
            q = y if kind == "C" else name.source.get("接收累积电量 / C")
            if values is not None and q is not None and len(values) >= len(x) and len(q) >= len(x):
                result.update(
                    levels=levels,
                    phase=phase + 1,
                    hold=meta.get("脉宽 / ms"),
                    segmentMean=float(np.mean(values[phase * 100 : len(x)]) * 1e6),
                    charge=float(q[len(x) - 1] * 1e6),
                )
        return result
    if kind == "t":
        result.update(mean=float(np.mean(y) * 1e6))
        if len(y) > 1:
            result["sigma"] = float(np.std(y, ddof=1) * 1e6)
    elif kind == "E" and len(x) >= 4 and np.ptp(x) >= 0.0029:
        # Free intercept: offset current is not assumed to be zero.
        u = x - np.mean(x)
        v = y - np.mean(y)
        g = float(np.dot(u, v) / np.dot(u, u))
        if g > 1e-12:
            result.update(resistance=1 / g, intercept=float((np.mean(y) - g * np.mean(x)) * 1e6))
    return result
