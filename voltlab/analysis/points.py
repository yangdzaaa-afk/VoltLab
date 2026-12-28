"""Point selection and bounded edits on the processed copy, without changing the abscissa."""

import math

import numpy as np


def nearest(x, value):
    """Return the zero-based position. Equal distances prefer the earlier acquisition."""
    if not len(x) or not math.isfinite(value):
        raise ValueError("请指定有效的横坐标")
    return int(np.argmin(np.abs(np.asarray(x, dtype=float) - value)))


def moved(value, lower, upper, height, delta, upward=True):
    """Map an integer screen displacement to the ordinate, preserving clicks without displacement."""
    if not all(map(math.isfinite, (value, lower, upper))) or not lower < upper:
        raise ValueError("纵轴边界无效")
    if type(height) is not int or not 1 <= height <= 100000 or type(delta) is not int:
        raise ValueError("请使用有效的绘图区")
    if not delta:
        return value
    span = upper - lower
    start = math.trunc((value - lower) * height / span)
    pixel = start - delta if upward else start + delta
    return lower + span * min(height, max(0, pixel)) / height


def keep_slice(size, left, right, compatible=False):
    if min(left, right) < 0 or left + right >= size - 1:
        raise ValueError("去除首尾后需要保留至少两个点")
    if compatible and left + right >= size // 2:
        raise ValueError(f"按 CHI 规则最多去除 {max(0, size // 2 - 1)} 个点，请减少点数或选择自定范围")
    return slice(left, size - right)
