"""Manual CHI-style peak and wave measurements on a single acquisition branch."""

from dataclasses import dataclass

import numpy as np


@dataclass
class Mark:
    first: int
    last: int
    apex: int
    height: float
    base: float
    area: float | None
    half: int | None
    other: int | None
    lines: list
    background: np.ndarray
    plateau: np.ndarray | None


def _anchors(x, lines, shape):
    expected = 2 if shape == "sigmoid" else 1
    if len(lines) != expected:
        raise ValueError("S 形波需要两条基线，峰只需一条")
    pairs = []
    for line in lines:
        a = np.asarray(line, dtype=np.float32)
        if a.shape != (4,) or not np.isfinite(a).all() or a[0] == a[2]:
            raise ValueError("请画一条横跨一定范围的基线")
        i, j = (int(np.argmin(np.abs(x - t))) for t in a[::2])
        if i == j:
            raise ValueError("基线两端落在同一个采样点，请拉开距离")
        if i > j:
            i, j = j, i
            a = a[[2, 3, 0, 1]]
        pairs.append((i, j, list(map(float, a))))
    pairs.sort(key=lambda p: p[0])
    lo, hi = pairs[0][0], pairs[-1][1]
    need = 5 if shape == "diffusion" else 10
    if hi - lo < need:
        raise ValueError(f"按采集顺序，所选范围至少应跨 {need} 个采样间隔")
    if expected == 2 and pairs[0][1] >= pairs[1][0]:
        raise ValueError("波前和平台两条基线不能重叠，请分别画在波的两侧")
    return lo, hi, [p[2] for p in pairs]


def _values(line, x, reverse=False):
    x1, y1, x2, y2 = line
    if reverse:
        return np.float32(y2 - (y2 - y1) * (x2 - x) / (x2 - x1))
    return np.float32((y2 - y1) * (x - x1) / (x2 - x1) + y1)


def _sum(products):
    # The legacy accumulator stores a float after adding each unrounded product.
    total = 0.0
    for v in products:
        total = float(np.float32(total + v))
    return total


def mark(x, y, shape, lines):
    """x is native V or s. y and all four anchor ordinates are unnormalized amperes."""
    if shape not in ("gaussian", "diffusion", "sigmoid"):
        raise ValueError("请选择高斯峰、扩散峰或 S 形波")
    x, y = np.asarray(x, dtype=np.float32), np.asarray(y, dtype=np.float32)
    if x.ndim != 1 or y.shape != x.shape or len(x) < 6 or not np.isfinite([x, y]).all():
        raise ValueError("需要至少 6 个有效采样点")
    lo, hi, anchors = _anchors(x, lines, shape)
    u = x[lo : hi + 1].astype(float)
    v = y[lo : hi + 1]
    base = _values(anchors[0], u)
    if not np.isfinite(base).all():
        raise ValueError("基线超出计算范围")
    if shape == "sigmoid":
        top = _values(anchors[1], u, True)
        a, b = sorted([anchors[0][1], anchors[1][3]])
        candidates = np.flatnonzero((v > a) & (v < b))
        if not len(candidates) or not np.isfinite(top).all():
            raise ValueError("波前与平台电流之间没有有效的采样点")
        center = np.abs((base + top) * np.float32(0.5))
        j = int(candidates[np.argmin(np.abs(center[candidates] - np.abs(v[candidates])))])
        delta = float(top[j] - base[j])
        if not delta:
            raise ValueError("两条基线在波位处重合")
        return Mark(lo, hi, lo + j, delta, float(base[j]), None, None, None, anchors, base, top)
    direction = 1 if _sum(v.astype(float) - base) > 0 else -1
    residual = v - base
    j = int(np.argmax(direction * residual))
    peak = float(residual[j])
    if direction * peak <= 0 or not np.isfinite(peak):
        raise ValueError("基线扣除后未检测到有效的峰高")
    weights = np.abs(np.diff(u)).astype(np.float32)
    weights = np.r_[weights, weights[-1]]
    end = j + 1 if shape == "diffusion" else len(u)
    eligible = residual[:end] * direction > 0
    area = _sum(residual[:end][eligible].astype(float) * weights[:end][eligible])
    distance = np.abs(residual - np.float32(peak * 0.5))
    half = lo + int(np.argmin(distance[: j + 1]))
    other = None
    if shape == "gaussian":
        other = lo + j + (int(np.argmin(distance[j:-1])) if j < len(u) - 1 else 0)
    return Mark(lo, hi, lo + j, peak, float(base[j]), area, half, other, anchors, base, None)
