"""Offline peak analysis for uniform linear sweeps, in acquisition order."""

from dataclasses import dataclass
from functools import lru_cache

import numpy as np


@dataclass(frozen=True)
class Peak:
    apex: int
    half: int
    trailing: int | None
    left: int
    right: int
    current: float
    area: float
    base_end: float


def rounded(x):
    return np.asarray(x, dtype=np.float32).astype(float)


@lru_cache(maxsize=24)
def derivative_weights(m, order=1):
    """Quadratic local polynomial derivative in the discrete Gram basis."""
    t = np.arange(-m, m + 1, dtype=float)
    n = 2 * m
    p1 = rounded(t / m)
    p2 = rounded((3 * t * t - m * (m + 1)) / (m * (n - 1)))
    w1 = 3 * n / ((n + 1) * (n + 2))
    w2 = 5 * n * (n - 1) / ((n + 1) * (n + 2) * (n + 3))
    if order == 2:
        return np.broadcast_to(rounded(p2 * w2 * rounded(6 / (m * (n - 1)))), (n + 1, n + 1))
    if order != 1:
        raise ValueError("当前仅支持一阶或二阶导数")
    return rounded(rounded(w1 * p1 * rounded(1 / m)) + np.outer(rounded(6 * t / (m * (n - 1))), p2 * w2))


def derivative(y, m, order=1):
    weights = derivative_weights(m, order)
    y = rounded(y)
    n = len(y)
    d = np.zeros(n, dtype=float)
    # One local polynomial per window, evaluated off-center at both ends.
    # Each accumulated term is stored at single precision in CHI.
    for j, c in enumerate(weights[m]):
        d[m : n - m] = rounded(d[m : n - m] + c * y[j : n - 2 * m + j])
        d[:m] = rounded(d[:m] + weights[:m, j] * y[j])
        d[n - m :] = rounded(d[n - m :] + weights[m + 1 :, j] * y[n - 2 * m - 1 + j])
    return d


def foot(d, at, bound, direction, sign):
    region = d[at:bound] if direction > 0 else d[bound : at + 1][::-1]
    if not len(region):
        return at
    cross = np.flatnonzero(sign * region < 0)
    delta = int(cross[0]) - 1 if cross.size else int(np.argmin(sign * region))
    return at + delta * direction


@dataclass(frozen=True)
class Wave:
    """The midpoint is measured between two local tangents, not from zero."""

    apex: int
    quarter: int
    left: int
    right: int
    current: float
    base: float
    base_end: float
    upper_start: float


def wave_candidate(x, y, d, left, right, sign, step):
    if not 0 <= left < right < len(x) or x[left] == x[right]:
        return
    xx, yy = x[left : right + 1], y[left : right + 1]
    dx = xx[-1] - xx[0]
    # CHI stores the two projected endpoints before interpolating between them.
    vl, vr = rounded(d[[left, right]] / step) * np.sign(dx)
    end, begin = rounded([yy[0] + dx * vl, yy[-1] - dx * vr])
    first = rounded(yy[0] + (end - yy[0]) * (xx - xx[0]) / dx)
    second = rounded(yy[-1] - (yy[-1] - begin) * (xx[-1] - xx) / dx)
    low, high = sorted([yy[0], yy[-1]])
    # The original compares the magnitudes separately, including near zero.
    between = np.flatnonzero((yy < high) & (yy > low))
    if not between.size:
        return
    err = abs(rounded(abs(rounded((first + second) / 2)) - abs(yy)))
    j = int(between[np.argmin(err[between])])
    iw = float(np.float32(second[j] - first[j]))
    if iw * sign <= 0:
        return
    q = int(np.argmin(abs(rounded(rounded(yy[: j + 1] - first[: j + 1]) - iw / 4))))
    if 2 * (j - q) > j:
        return
    return Wave(left + j, left + q, left, right, iw, float(first[j]), float(end), float(begin))


def candidate(x, y, d, left, right, sign, step, shape):
    if not 0 <= left < right < len(x):
        return
    xx = x[left : right + 1]
    yy = y[left : right + 1]
    dx = xx[-1] - xx[0]
    if shape == "diffusion":
        slope = float(np.float32(d[left] / step)) * np.sign(dx)
        last = float(np.float32(yy[0] + dx * slope))
    else:
        last = yy[-1]
    baseline = rounded(yy[0] + (last - yy[0]) * (xx - xx[0]) / dx)
    residual = rounded(yy - baseline)
    # Choose the extreme raw current on the permitted side of the baseline.
    eligible = np.flatnonzero((sign * residual > 0) & (sign * yy > 0))
    if not eligible.size:
        # A zero-current candidate consumes its search interval, but is
        # omitted at the report stage (CHI 0x59B7B6 / 0x59C66D).
        return Peak(left, left, None, left, right, 0.0, 0.0, float(last))
    top = int(eligible[np.argmax(sign * yy[eligible])])
    ip = residual[top]
    half = int(np.argmin(abs(rounded(residual[: top + 1] - ip / 2))))
    if shape != "time" and 2 * (top - half) > top:
        return
    stop = top + 1 if shape == "diffusion" else len(xx)
    trailing = None
    if shape in ("gaussian", "time"):
        if top >= len(xx) - 1:
            return
        trailing = left + top + int(np.argmin(abs(rounded(residual[top:-1] - ip / 2))))
    h = abs(rounded(np.diff(xx)))
    area = 0.0
    for v, delta in zip(residual[:stop], np.r_[h, h[-1]]):
        if v * sign > 0:
            area = float(np.float32(area + v * delta))
    return Peak(left + top, left + half, trailing, left, right, float(ip), area, float(last))


def regular(x, step):
    """Only allow monotone sample intervals, including single-precision storage noise."""
    if not np.isfinite(step) or step <= 0 or x[0] == x[-1]:
        return False
    diff = np.diff(x) * np.sign(x[-1] - x[0])
    if np.any(diff <= 0):
        return False
    error = np.abs(diff - step)
    base = step * 2e-5 + 1e-10
    if np.all(error <= base):
        return True
    # A subtraction of two rounded coordinates can lose up to half
    # a spacing from each endpoint. Never stretch a nonuniform ASCII grid.
    if np.max(error) > step * 0.01 or np.max(np.abs(x)) > 100:
        return False
    stored = np.asarray(x, dtype=np.float32)
    if not np.array_equal(stored, x):
        return False
    radius = np.spacing(np.abs(stored)).astype(float) * 0.5
    bound = base + (radius[0] + radius[-1]) / (len(x) - 1) + radius[:-1] + radius[1:]
    # The last pulse coordinate may be snapped to the requested end.
    # This compares one rounded endpoint with many rounded increments.
    bound[-1] += radius[0] + len(x) * float(np.spacing(np.float32(step))) * 0.5
    return bool(np.all(error <= bound))


def detect(x, y, span=0.5, shape="diffusion", polarity="scan", step=None):
    """Return individual peaks in V, A and V·A. No ordinate scaling or iR here."""
    if shape not in ("diffusion", "gaussian", "sigmoid") or polarity not in ("scan", "up", "down"):
        raise ValueError("请选择峰形和方向")
    if len(x) != len(y) or len(x) < 6 or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("需要至少 6 个有效采样点")
    if not np.isfinite(span) or span <= 0:
        raise ValueError("搜索宽度必须大于零")
    if step is None:
        step = abs(float(x[-1] - x[0])) / (len(x) - 1)
    if not regular(x, step):
        raise ValueError("自动寻峰需要单向等间隔的原始扫描段")
    step = float(np.float32(step))
    span = float(np.float32(span))
    if not step or not np.isfinite(span) or span / step > 2e9:
        raise ValueError("搜索宽度或采样间隔超出范围")
    radius = max(1, int(span / step) // 2)
    m = max(2, min(24, int(0.04 / step) // 2))
    if len(x) <= 2 * m + 1:
        return []
    sign = 1 if (polarity == "up" or (polarity == "scan" and x[0] > x[-1])) else -1
    x, y = rounded(x), rounded(y)
    slope = derivative(y, m)
    d = sign * (derivative(y, m, 2) if shape == "sigmoid" else slope)
    # Every derivative on either side of the candidate must have the right sign.
    if not np.any(np.diff(y)):
        return []
    indices = np.arange(m, len(x) - m - 1)
    wrong_left = np.r_[0, np.cumsum(d < 0)]
    wrong_right = np.r_[0, np.cumsum(d > 0)]
    valid = (wrong_left[indices] == wrong_left[indices - m]) & (
        wrong_right[indices + 1] == wrong_right[indices + m + 1]
    )
    peaks = []
    skip = -1
    offset = radius // 4 + 1
    for index in indices[valid]:
        i = int(index)
        if i <= skip:
            continue
        left = foot(slope, max(i - offset, 0), max(i - radius, 0), -1, 1 if slope[i - 1] > 0 else -1)
        right = foot(
            slope, min(i + offset, len(x) - 1), min(i + radius, len(x)), 1, 1 if slope[i + 1] > 0 else -1
        )
        if (shape == "diffusion" and 3 * (i - left) < radius) or (
            shape != "diffusion" and 3 * (right - left) < 2 * radius
        ):
            continue
        if shape == "sigmoid":
            peak = wave_candidate(x, y, slope, left, right, sign, step)
        else:
            peak = candidate(x, y, slope, left, right, sign, step, shape)
        if peak:
            if peak.current != 0:
                peaks.append(peak)
            skip = i + radius
    return peaks


def _steepest(d, i, side, bound):
    """Position of the first local slope extreme on one side of the apex."""
    extreme = d[i + side]
    sign = 1 if extreme > 0 else -1
    offset = 2
    for j in range(2, abs(bound - i)):
        value = d[i + side * j]
        if sign * value <= sign * extreme:
            break
        offset, extreme = j, value
    return offset, sign


def detect_time(x, y, minimum=0.1, maximum=10.0, threshold=0.0, polarity="up"):
    """Current peaks on a uniform time grid. Widths in s, threshold in A."""
    if len(x) != len(y) or len(x) < 2 or not np.isfinite([x, y]).all():
        raise ValueError("需要至少 2 个有效采样点")
    if not np.isfinite([minimum, maximum, threshold]).all() or not 0 < minimum < maximum or threshold < 0:
        raise ValueError("请填写由小到大的两个正峰宽和非负电流阈值")
    if polarity not in ("up", "down"):
        raise ValueError("请指定向上或向下的时间峰")
    dt = (x[-1] - x[0]) / (len(x) - 1)
    if dt <= 0 or not np.allclose(np.diff(x), dt, rtol=1e-4, atol=1e-12):
        raise ValueError("计时寻峰需要等间隔、递增的秒数")
    lo, hi, threshold, step = rounded([minimum, maximum, threshold, dt])
    if not step or hi / step > 8e8 or not np.isfinite([lo, hi, threshold, step]).all():
        raise ValueError("峰宽或采样间隔超出范围")
    limit = max(1, int(2.5 * lo / step))
    span = max(1, int(2.5 * hi / step))
    if len(x) < 16 or not np.ptp(y):
        return []
    sign = 1 if polarity == "up" else -1
    x, y = rounded(x), rounded(y)
    d = derivative(y, 3)
    result = []
    skip = -1
    indices = np.arange(7, len(x) - 8)
    neg = np.r_[0, np.cumsum(d * sign < 0)]
    pos = np.r_[0, np.cumsum(d * sign > 0)]
    valid = (neg[indices] == neg[indices - 7]) & (pos[indices + 1] == pos[indices + 8])
    for index in indices[valid]:
        i = int(index)
        if i <= skip:
            continue
        low, high = max(0, i - span), min(len(x), i + span)
        a, sa = _steepest(d, i, -1, low)
        b, sb = _steepest(d, i, 1, high)
        w = max(a, b)
        left = foot(d, i - a, max(low, i - a - 3 * w), -1, sa)
        right = foot(d, i + b, min(high, i + b + 3 * w), 1, sb)
        ha, hb = abs(rounded(y[i] - y[[left, right]]))
        if max(ha, hb) > 3 * min(ha, hb):
            left = foot(d, left, max(low, left - 10 * w), -1, sa)
            # 0x458EA4 skips extending the right foot when the enlarged
            # search would touch the upper bound. Keep the first-pass value.
            if right + 10 * w < high:
                right = foot(d, right, right + 10 * w, 1, sb)
            ha, hb = abs(rounded(y[i] - y[[left, right]]))
            if max(ha, hb) > 10 * min(ha, hb):
                continue
        if not limit <= right - left <= span:
            continue
        p = candidate(x, y, d, left, right, sign, step, "time")
        if p and abs(p.current) >= threshold:
            skip = right
            if p.current:
                result.append(p)
    return result
