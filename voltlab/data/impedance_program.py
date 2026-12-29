"""Ideal setpoints for preview and signal trials, independent of the instrument clock."""

import math

import numpy as np


def spacing(interval, frequency, cycles):
    """One accepted point cannot arrive before the cycles used to make it."""
    return max(interval, (cycles if frequency < 10 else 1) / frequency)


def frequencies(high, low, density):
    count = max(1, math.ceil(round(math.log10(high / low) * density, 10))) + 1
    grid = high * 10 ** (-np.arange(count, dtype=float) / density)
    grid[0] = high
    grid[-1] = low
    if np.any(np.diff(grid) >= 0):
        raise ValueError("相邻频率间隔过小，请增大频率范围或减小每十倍频点数")
    return grid


def band(f):
    return min(5, max(1, math.ceil(round(-math.log10(f), 10))))


def biases(start, stop, step):
    """Complete steps only. Account for conversion between input scales at 1 nV."""
    if any(type(x) not in (int, float) or not -10.000000001 <= x <= 10.000000001 for x in (start, stop)):
        raise ValueError("请核对参比标度下的偏置电位")
    if type(step) not in (int, float) or not 0.001 <= step <= 0.25:
        raise ValueError("请核对阻抗扫描电位步长")
    span = abs(stop - start)
    if not 0.01 - 1.1e-9 <= span <= 13.1 + 1.1e-9:
        raise ValueError("电位扫描跨度需在 0.01 至 13.1 V 之间")
    if step > span + 1.1e-9:
        raise ValueError("电位间隔不能大于扫描跨度")
    n = math.floor((span + 1.1e-9) / step)
    return start + math.copysign(1, stop - start) * np.minimum(np.arange(n + 1) * step, span)


def legacy_biases(start, stop, step):
    """21.02 stores each addition as binary32 and compares within 0.1 mV."""
    biases(start, stop, step)
    direction = 1 if stop > start else -1
    edge = direction * float(np.float32(stop)) + float(np.float32(0.0001))
    x, delta = np.float32(start), np.float32(direction * step)
    values = []
    while direction * float(x) <= edge:
        values.append(float(x))
        x += delta
    return np.asarray(values)
