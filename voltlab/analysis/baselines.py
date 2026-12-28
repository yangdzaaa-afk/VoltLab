"""Non-destructive polynomial and local baselines in acquisition coordinates.

The two compatibility modes retain the endpoints of each excluded window.
All analysis uses physical units before area and display scaling.
"""

from dataclasses import dataclass

import numpy as np

from voltlab.analysis.peaks.autopeak import rounded


@dataclass(frozen=True)
class Fit:
    values: np.ndarray
    difference: np.ndarray
    included: np.ndarray
    anchors: np.ndarray | None = None


def _evaluate(coeff, x):
    result = np.full_like(x, coeff[0])
    power = np.ones_like(x)
    for a in coeff[1:]:
        power *= x
        result += a * power
    return result


def _sum(values):
    return float(np.cumsum(values, dtype=np.float64)[-1])


def _orthogonal(x, y, degree):
    """Monic orthogonal polynomials under the empirical measure of retained X."""
    size = degree + 1
    older = np.zeros(size)
    poly = np.zeros(size)
    poly[0] = 1.0
    coeff = np.zeros(size)
    last_norm = 0.0
    for k in range(size):
        basis = _evaluate(poly[: k + 1], x)
        square = basis * basis
        norm = _sum(square)
        if not norm > 0:
            raise ValueError("有效基线点的横坐标不足，无法构造正交多项式")
        coeff += (_sum(y * basis) / norm) * poly
        if k < degree:
            alpha = _sum(x * square) / norm
            beta = norm / last_norm if k else 0.0
            following = np.r_[0.0, poly[:-1]] - alpha * poly - beta * older
            older, poly = poly, following
            last_norm = norm
    return coeff


def _inverse(batch):
    """Full-pivot Gauss-Jordan inversion, evaluated in parallel for small systems."""
    a = batch.copy()
    n, size, _ = a.shape
    ids = np.arange(n)
    free = np.ones((n, size), dtype=bool)
    swaps = []
    for _ in range(size):
        available = free[:, :, None] & free[:, None, :]
        costs = np.where(available, abs(a), -1.0).reshape(n, -1)
        # On tied pivots the last one in row order is used.
        best = costs.shape[1] - 1 - costs[:, ::-1].argmax(axis=1)
        i, j = divmod(best, size)
        swaps.append((i, j))
        free[ids, j] = False
        a[ids, i], a[ids, j] = a[ids, j], a[ids, i]
        pivot = a[ids, j, j]
        if np.any(pivot == 0):
            raise ValueError("分组拟合近似奇异，请调低阶数或改用全点拟合")
        a[ids, j, j] = 1.0
        a[ids, j] *= (1.0 / pivot)[:, None]
        factors = a[ids, :, j].copy()
        factors[ids, j] = 0.0
        row = a[ids, j].copy()
        a[ids, :, j] = 0.0
        a[ids, j] = row
        a -= factors[:, :, None] * row[:, None, :]
    for i, j in reversed(swaps):
        a[ids, :, i], a[ids, :, j] = a[ids, :, j], a[ids, :, i]
    return a


def _candidates(x, y):
    n, width = x.shape
    basis = np.ones((n, width, width))
    for j in range(1, width):
        basis[:, :, j] = basis[:, :, j - 1] * x
    gram = np.zeros_like(basis)
    rhs = np.zeros_like(x)
    for j in range(width):
        z = basis[:, j, :]
        gram += z[:, :, None] * z[:, None, :]
        rhs += z * y[:, j, None]
    inverse = _inverse(gram)
    coeff = np.zeros_like(rhs)
    for j in range(width):
        coeff += inverse[:, :, j] * rhs[:, j, None]
    return coeff


def _grouped(x, y, degree):
    """Fit interleaved subsets and select the smallest sum of squared relative errors."""
    width = degree + 1
    count = len(x) // width
    positions = np.arange(width) * count
    live = y != 0
    if not live.any():
        raise ValueError("有效点的信号全为零，无法比较相对残差")
    u, v = x[live], y[live]
    # For long records reduce all weighted residual evaluations to a small
    # triangular system, retaining the same sum-of-squares objective.
    reduced = None
    if count * len(u) > 4_000_000:
        design = np.polynomial.polynomial.polyvander(u, degree) / v[:, None]
        reduced = np.linalg.qr(np.column_stack((design, -np.ones(len(v)))), mode="r")
    best = None
    best_score = np.inf
    step = min(2048, max(1, 400_000 // len(u))) if reduced is None else 2048
    for k in range(0, count, step):
        idx = positions + np.arange(k, min(k + step, count))[:, None]
        coeffs = _candidates(x[idx], y[idx])
        if reduced is None:
            out = np.broadcast_to(coeffs[:, :1], (len(idx), len(u))).copy()
            power = np.ones_like(u)
            for j in range(1, width):
                power *= u
                out += coeffs[:, j, None] * power
            scores = np.sum(np.square(out - v) / np.square(v), axis=1)
        else:
            terms = np.column_stack((coeffs, np.ones(len(idx)))) @ reduced.T
            scores = np.sum(terms * terms, axis=1)
        i = int(np.argmin(scores))
        if scores[i] < best_score:
            best_score = float(scores[i])
            best = coeffs[i], idx[i]
    if best is None or not np.isfinite(best_score) or best_score >= 1.0e20:
        raise ValueError("分组拟合得不到稳定的基线，请改用全点拟合")
    return best


def polynomial(x, y, windows, degree, method="stable"):
    """Fit without reordering a descending scan or overwriting raw data."""
    if method not in ("stable", "orthogonal", "grouped"):
        raise ValueError("未知基线拟合方法")
    compat = method != "stable"
    if not 0 <= degree <= 8 or (compat and degree < 1):
        raise ValueError("原厂兼容拟合使用 1 至 8 阶，全点拟合可用 0 阶")
    if not windows or (compat and len(windows) > 5):
        raise ValueError("原厂兼容模式需要 1 至 5 组峰区")
    if len(x) != len(y) or len(x) <= degree or not np.isfinite([x, y]).all():
        raise ValueError("需要足够的有效原始点")
    u, v = (rounded(x), rounded(y)) if compat else (np.asarray(x, float), np.asarray(y, float))
    mask = np.ones(len(u), bool)
    for pair in windows:
        a, b = sorted(rounded(pair) if compat else pair)
        if not np.isfinite([a, b]).all() or a == b:
            raise ValueError("峰区两端必须为不同的有效数值")
        region = ((u > a) & (u < b)) if compat else ((u >= a) & (u <= b))
        if not region.any():
            raise ValueError("排除区间没有覆盖采样点")
        mask &= ~region
    if mask.sum() < degree + 1 or len(np.unique(u[mask])) <= degree:
        raise ValueError("有效基线点太少，请缩小峰区或调低阶数")
    if not compat:
        if mask.sum() <= degree + 1 or not mask[0] or not mask[-1]:
            raise ValueError("峰区两端均需保留足够的基线点")
        fitted = np.polynomial.Polynomial.fit(u[mask], v[mask], degree)(u)
        return Fit(fitted, v - fitted, mask)
    a, b = u[mask], v[mask]
    anchors = None
    with np.errstate(over="raise", invalid="raise", divide="raise"):
        try:
            if method == "orthogonal":
                coeff = _orthogonal(a, b, degree)
            else:
                coeff, idx = _grouped(a, b, degree)
                anchors = np.flatnonzero(mask)[idx]
            fitted = rounded(_evaluate(coeff, u))
            difference = rounded(v - fitted)
        except (FloatingPointError, np.linalg.LinAlgError):
            raise ValueError("基线拟合数值不稳定，请减小阶数或改用全点拟合") from None
    if not np.isfinite([fitted, difference]).all():
        raise ValueError("基线拟合超出有效范围")
    return Fit(fitted, difference, mask, anchors)


def drawn(x, y, anchors, mode="local"):
    """Apply the explicit segment-only or CHI drag-direction correction.

    Anchor order is significant in CHI mode. A sloped drag removes the change
    from the first height, continuing at that change after the second point.
    A horizontal drag removes a constant from the entire selected segment.
    """
    if mode not in ("local", "chi", "constant"):
        raise ValueError("未知画线方式")
    if len(x) != len(y) or len(x) < 2 or not np.isfinite([x, y]).all():
        raise ValueError("画线需要有效的电位或时间序列")
    if len(anchors) != 4 or not np.isfinite(anchors).all():
        raise ValueError("请指定画线两端的坐标")
    x1, y1, x2, y2 = map(float, anchors)
    u, v = np.asarray(x, float), np.asarray(y, float)
    if mode == "chi":
        u, v = rounded(u), rounded(v)
        x1, y1, x2, y2 = rounded(anchors)
    if x1 == x2:
        raise ValueError("画线两端的横坐标不能相同")
    if min(x1, x2) < min(u) - 1.0e-10 or max(x1, x2) > max(u) + 1.0e-10:
        raise ValueError("请在采样范围内画线")
    if mode == "chi":
        first, last = (int(np.argmin(abs(rounded(u - a)))) for a in (x1, x2))
    else:
        first, last = (int(np.argmin(abs(u - a))) for a in (x1, x2))
    if first == last:
        raise ValueError("画线至少跨过两个采样点")
    mask = np.ones(len(u), bool)
    if mode == "constant" or (mode == "chi" and y1 == y2):
        base = np.full_like(v, y1)
    elif mode == "chi":
        slope = float(np.float32((y2 - y1) / (x2 - x1)))
        sequence = np.arange(len(u))
        mask = sequence >= first if first < last else sequence <= first
        clipped = np.clip(sequence, min(first, last), max(first, last))
        base = np.where(mask, slope * (u[clipped] - x1), 0.0)
    else:
        mask = (u >= min(x1, x2)) & (u <= max(x1, x2))
        base = np.where(mask, y1 + (u - x1) * (y2 - y1) / (x2 - x1), 0.0)
    result = rounded(v - base) if mode == "chi" else v - base
    return Fit(base, result, mask, np.array([first, last]))


def require_stable(fit, x, y, degree, method):
    """Reject numerical drift greater than one per mille of retained peak amplitude.

    The orthogonal solution should agree with a centered least-squares fit. An
    interpolating subset must pass through its own anchors. These comparisons
    are stability checks, not error estimates of an electrochemical measurement.
    """
    if method == "stable":
        return
    mask = fit.included
    u, v = rounded(x), rounded(y)
    scale = float(np.max(abs(v[mask])))
    if method == "grouped":
        error = float(np.max(abs(fit.difference[fit.anchors])))
    else:
        reference = np.polynomial.Polynomial.fit(u[mask], v[mask], degree)(u)
        error = float(np.max(abs(reference - fit.values)))
    if not np.isfinite(error) or error > scale * 0.001:
        raise ValueError("兼容拟合数值不稳定，偏差超过保留信号最大幅值的 0.1%。请降低阶数或使用全点拟合")
