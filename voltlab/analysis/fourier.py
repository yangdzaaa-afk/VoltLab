"""Independent FTACV analysis on original samples in acquisition order.

Use complete excitation periods for quantitative amplitudes during acquisition.
The finite-record calculation below is solely for comparison to legacy exports.
"""

from dataclasses import dataclass

import numpy as np

from voltlab.data.fourier import TOTALS, orders

from .signals import endpoint_trend


@dataclass(frozen=True)
class Curve:
    x: np.ndarray
    y: np.ndarray
    block: int


@dataclass(frozen=True)
class Periods:
    x: np.ndarray
    dc: np.ndarray
    rms: np.ndarray
    peak: np.ndarray
    remaining: int


def _vectors(x, y):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    if x.ndim != 1 or x.shape != y.shape or not np.isfinite(x).all() or not np.isfinite(y).all():
        raise ValueError("FTACV 需要等长、有限的电位和原始电流")
    if len(x) > max(TOTALS):
        raise ValueError("FTACV 单次记录超出点数范围")
    return x, y


def periods(x, y, points):
    """Return signed DC, AC RMS and one-sided peak amplitudes, without padding.

    All harmonic columns use the same carrier period and DC-potential coordinate.
    The incomplete tail is kept by the caller and never enters these statistics.
    """
    stop = orders(points).stop
    x, y = _vectors(x, y)
    count, left = divmod(len(y), points)
    block = (count, points)
    potential = x[: count * points].reshape(block).mean(axis=1)
    vectors = y[: count * points].reshape(block)
    dc = vectors.mean(axis=1)
    ac = vectors - dc[:, None]
    rms = np.sqrt(np.mean(ac * ac, axis=1))
    peak = np.abs(np.fft.rfft(ac, axis=1)[:, 1:stop]) * (2.0 / points)
    return Periods(potential, dc, rms, peak, left)


def spectrum(y, points, frequency):
    """Single-sided peak amplitudes in A for the recorded integer periods."""
    orders(points)
    if type(frequency) not in (int, float) or not 0.1 <= frequency <= 50:
        raise ValueError("频谱需要有效的 FTACV 频率")
    y = np.asarray(y, dtype=float)
    if y.ndim != 1 or len(y) < points or len(y) > max(TOTALS) or not np.isfinite(y).all():
        raise ValueError("频谱至少需要一个完整的有限采样周期")
    n = len(y) // points * points
    amps = np.abs(np.fft.rfft(y[:n])) / n
    amps[1:-1] *= 2
    return Curve(np.fft.rfftfreq(n, 1 / (points * frequency)), amps, n)


def _mean(block):
    # The archived export sums sequentially in float32, even for DC potentials.
    return np.cumsum(block, axis=1, dtype=np.float32)[:, -1] / block.shape[1]


def _legacy_curve(x, y, width, segments, dc=False):
    n = len(y) // width

    def blocks(a):
        return a[: n * width].reshape(n, width)

    xbar = _mean(blocks(x))
    current = blocks(y)
    avg = _mean(current)
    if not dc:
        avg = _mean(np.abs(current - avg[:, None]))
        if segments == 2:
            avg[n // 2 + 1 :] *= -1
    return Curve(xbar.astype(float), avg.astype(float), width)


def legacy(x, y, points, segments):
    """21.02 text-export comparison, in order AC, DC, then resolvable harmonics.

    The program uses a rectangular mask with asymmetric endpoints, integer
    window lengths and a return-branch sign. Do not label these values as peaks.
    No export operation here can overwrite the input signal.
    """
    harmonics = orders(points)
    x, y = _vectors(x, y)
    n = len(y)
    if n not in TOTALS or type(segments) is not int or segments not in (1, 2):
        raise ValueError("原厂对照需要完整的 FTACV 数据以及扫描段数")
    x, y = x.astype(np.float32), y.astype(np.float32)
    result = [_legacy_curve(x, y, points, segments, dc) for dc in (False, True)]
    data, _, _ = endpoint_trend(y, points)
    bins = np.fft.fft(data)
    for k in harmonics:
        center = k * (n // points)
        band = np.zeros_like(bins)
        for j in (center, n - center):
            band[j - 20 : j + 20] = bins[j - 20 : j + 20]
        filtered = np.fft.ifft(band).real.astype(np.float32)
        result.append(_legacy_curve(x, filtered, points // k, segments))
    return tuple(result)
