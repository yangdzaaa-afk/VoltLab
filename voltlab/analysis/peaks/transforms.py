"""Numerical features of the CHI 21.02 Graphics menu.

Physical inputs stay in reference volts, amperes, V/s and rpm. Potential
offsets and plot unit changes are applied after feature selection.
"""

import math

import numpy as np

from voltlab.analysis.peaks.autopeak import derivative, rounded


def scalar(v):
    if not math.isfinite(v) or abs(v) > np.finfo(np.float32).max:
        raise ValueError("数值超出单精度范围")
    return float(np.float32(v))


def crossing(y):
    """First adjacent pair straddling zero. Resolve a tie toward the earlier sample."""
    hits = np.flatnonzero(((y[:-1] >= 0) & (y[1:] <= 0)) | ((y[:-1] <= 0) & (y[1:] >= 0)))
    if hits.size:
        k = int(hits[0])
        return k + int(abs(y[k + 1]) < abs(y[k]))
    return None


def polarization(x, y, width=0.03, area=0.0, center=None):
    x, y = rounded(x), rounded(y)
    if len(x) != len(y) or len(x) < 3 or not np.isfinite([x, y]).all():
        raise ValueError("极化电阻需要有效的电位扫描")
    if not (np.all(np.diff(x) > 0) or np.all(np.diff(x) < 0)):
        raise ValueError("极化电阻需要单向、无重复的电位")
    width, area = scalar(width), scalar(area)
    if width <= 0 or area < 0:
        raise ValueError("窗口总宽必须为正，请核对电极面积")
    if center is None:
        k = crossing(y)
        if k is None:
            raise ValueError("电流没有过零，请核对数据或手动指定中心电位")
        step = scalar(0.001)
        center = math.copysign(math.floor(abs(x[k]) / step + 0.5) * step, x[k])
    center = scalar(center)
    lo, hi = rounded([center - width / 2, center + width / 2])
    if lo < min(x) or hi > max(x):
        raise ValueError("极化电阻选区超出采集范围，请缩小总宽或修改中心")
    keep = (x >= lo) & (x <= hi)
    if keep.sum() < 3:
        raise ValueError("选区内不足三个采样点，请加宽窗口")
    return center, x[keep], rounded(y[keep] / area) if area else y[keep]


def fit_line(x, y):
    """CHI stores the three coefficients in single precision after centered sums."""
    x, y = rounded(x), rounded(y)
    if len(x) != len(y) or len(x) < 3 or not np.isfinite([x, y]).all():
        raise ValueError("线性拟合至少需要三个有效点")
    x0, y0 = float(np.mean(x)), float(np.mean(y))
    u, v = x - x0, y - y0
    xx, yy, xy = np.sum(u * u), np.sum(v * v), np.sum(u * v)
    if xx == 0 or yy == 0:
        raise ValueError("横坐标或纵坐标无变化，不能报告线性拟合")
    slope = scalar(xy / xx)
    return slope, scalar(y0 - slope * x0), scalar(xy / math.sqrt(xx * yy))


def rp(slope):
    if not slope:
        raise ValueError("拟合斜率为零，无法计算极化电阻")
    return scalar(1 / abs(float(slope)))


def graph_point(kind, rate, rpm, current, potential):
    value = scalar(rate if kind in ("rate", "sqrt", "log") else rpm)
    i = abs(scalar(current))
    if value <= 0 or i == 0:
        raise ValueError("扫速或转速应为正，且目标信号须非零")
    if kind == "rate":
        return value, i
    if kind == "sqrt":
        return scalar(math.sqrt(value)), i
    if kind == "log":
        return scalar(math.log10(value)), scalar(potential)
    root = scalar(math.sqrt(2 * 3.14159265 * value / 60))
    if kind == "levich":
        return root, i
    if kind == "kl":
        return scalar(1 / root), scalar(1 / i)
    raise ValueError("未知峰参数图")


def current_difference(x, y, e1, e2):
    """Only strict interior local minima in distance are valid.

    The original can silently use point zero when no minimum exists. Do not
    replace an out-of-range target or tied neighboring samples with that point.
    """
    x, y = rounded(x), rounded(y)

    def nearest(e):
        d = abs(rounded(x - scalar(e)))
        indices = np.flatnonzero((d[1:-1] < d[:-2]) & (d[1:-1] < d[2:]))
        if not indices.size:
            raise ValueError("两点法需能唯一定位扫描内部点，请调整电位")
        return int(indices[0]) + 1

    a, b = nearest(e1), nearest(e2)
    delta = abs(scalar(y[a] - y[b]))
    if a == b or not delta:
        raise ValueError("两点重合或电流差为零")
    return a, b, delta


def semilog(x, y, wave, lo, hi, legacy=False):
    """Compute log10[(iw - I)/I] for one S-wave with a leading tangent."""
    left, right = wave.left, wave.right
    step = scalar(abs(x[-1] - x[0]) / (len(x) - 1))
    if step <= 0 or not 0 <= left < right < len(x) or len(x) != len(y):
        raise ValueError("半对数图需要有效的单向等间隔采样")
    m = max(2, min(24, int(0.04 / step) // 2))
    if len(x) <= 2 * m + 1:
        raise ValueError("采样点不足，无法估计波前切线")
    x, y = rounded(x), rounded(y)
    slope = scalar(derivative(y, m)[left] / step) * np.sign(x[1] - x[0])
    idx = np.arange(left, right + 1)
    idx = idx[(x[idx] >= scalar(lo)) & (x[idx] <= scalar(hi))]
    net = rounded(y[idx] - y[left] - (x[idx] - x[left]) * slope)
    tiny = scalar(1.0e-20)
    safe = np.where(net == 0, tiny, net)
    ratio = rounded((wave.current - safe) / safe)
    valid = (net != 0) & (ratio > 0) & np.isfinite(ratio)
    if not np.isfinite(ratio).all():
        raise ValueError("比值溢出，请检查电流单位")
    dropped = len(idx) - int(valid.sum())
    if not legacy:
        idx, ratio = idx[valid], ratio[valid]
    if not len(idx):
        raise ValueError("窗口内没有可取对数的点")
    return rounded(np.log10(np.where(ratio <= 0, tiny, ratio))), x[idx], dropped, slope
