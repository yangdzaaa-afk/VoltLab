"""Numerical operations in acquisition order. All functions return new arrays."""

import math
from functools import lru_cache

import numpy as np
from scipy.signal import fftconvolve

from voltlab.analysis.peaks.autopeak import derivative_weights, rounded


@lru_cache(maxsize=128)
def gram(m, order=0):
    """Local polynomial weights, with separate rows for both edges."""
    if not 2 <= m <= 24 or not 0 <= order <= 5 or order > 2 * m:
        raise ValueError("平滑或求导需 5–49 个奇数点，且点数大于阶数")
    if order in (1, 2):
        return derivative_weights(m, order)
    n = 2 * m
    t = np.arange(-m, m + 1, dtype=float)
    M = m * (m + 1)
    p0 = np.ones_like(t)
    p1 = rounded(t / m)
    p2 = rounded((3 * t * t - M) / (m * (n - 1)))

    def factor(k):
        numerator = float(np.prod(np.arange(n - k + 1, n + 1, dtype=np.float32), dtype=np.float32))
        denominator = float(np.prod(np.arange(n + 1, n + k + 2, dtype=np.float32), dtype=np.float32))
        return (2 * k + 1) * numerator / denominator

    if order == 0:
        out = np.zeros((n + 1, n + 1))
        for k, p in enumerate((p0, p1, p2)):
            out = rounded(out + np.outer(p, factor(k) * p))
        return out
    den = m * (m - 1) * (n - 1)
    p3 = rounded(t * (5 * t * t - 3 * M + 1) / den)
    p4 = rounded((35 * t**4 - (30 * M - 25) * t * t + 3 * M * (M - 2)) / (2 * den * (n - 3)))
    if order == 3:
        p, d = p3, 30 / den
    elif order == 4:
        p, d = p4, 420 / (den * (n - 3))
    else:
        a = 18 / (5 * (n - 4))
        p = rounded(a * t * p4 - 4 * (n + 5) / (5 * (n - 4)) * p3)
        d = a * 5 * rounded(420 / (den * (n - 3)))
    return np.broadcast_to(rounded(factor(order) * p * rounded(d)), (n + 1, n + 1))


def local(y, points, order=0, step=1.0):
    if not 5 <= points <= 49 or points % 2 != 1:
        raise ValueError("窗口点数必须为 5–49 的奇数")
    if len(y) < points:
        raise ValueError(f"当前段不足 {points} 点，请减小窗口或等待更多数据")
    if not step or not np.isfinite(step):
        raise ValueError("需要有效的采样间隔")
    m = points // 2
    weights = gram(m, order)
    y = rounded(y)
    length = len(y)
    out = np.zeros(length, dtype=float)
    for j, w in enumerate(weights[m]):
        out[m : length - m] = rounded(out[m : length - m] + w * y[j : length - 2 * m + j])
        out[:m] = rounded(out[:m] + weights[:m, j] * y[j])
        out[-m:] = rounded(out[-m:] + weights[m + 1 :, j] * y[length - 2 * m - 1 + j])
    for _ in range(order):
        out = rounded(out / float(np.float32(step)))
    return out


def integral(y, step):
    """Trapezoidal integral from the first sample with CHI-style accumulation."""
    y = rounded(y)
    step = float(np.float32(step))
    if len(y) > 30000:
        return np.r_[0.0, np.cumsum((y[1:] + y[:-1]) * (step / 2))]
    out = np.zeros_like(y)
    s = float(np.float32(y[0] * step / 2))
    for i in range(1, len(y)):
        out[i] = np.float32(s + y[i] * step / 2)
        s = float(np.float32(s + y[i] * step))
    return out


def semi(y, step, derivative=False):
    """Causal half integral, optionally applied to a seven-point derivative."""
    y = local(y, 7, 1, step) if derivative else rounded(y)
    step = abs(float(np.float32(step)))
    n = len(y)
    if n > 1500:
        j = np.arange(1, n, dtype=float)
        kernel = np.r_[1.0, np.cumprod(1 - 0.5 / j)]
        return math.sqrt(step) * fftconvolve(y, kernel)[:n]
    kernel = np.ones(n)
    for j in range(1, n):
        kernel[j] = np.float32(kernel[j - 1] * (2 * j - 1) / (2 * j))
    out = np.zeros(n)
    for i, v in enumerate(y):
        out[i:] = rounded(out[i:] + v * kernel[: n - i])
    return rounded(out * float(np.float32(math.sqrt(step))))


def fft_size(n):
    return 1 << (n - 1).bit_length()


def endpoint_trend(y, width=8):
    """Remove the line defined by the mean of the first and last blocks."""
    if not 1 <= width <= len(y):
        raise ValueError(f"傅里叶处理至少需要 {width} 点")
    y = rounded(y)
    left = right = 0.0
    for a, b in zip(y[:width], y[-width:]):
        left = float(np.float32(left + a / width))
        right = float(np.float32(right + b / width))
    slope = float(np.float32((right - left) / len(y)))
    return rounded(y - left - slope * np.arange(len(y))), left, slope


def lowpass(y, step, cutoff):
    """Remove the interior frequency bins after separating the endpoint trend."""
    n = fft_size(len(y))
    data, intercept, slope = endpoint_trend(y)
    h = abs(float(np.float32(step)))
    if not 0 < cutoff < 0.5 / h:
        raise ValueError(f"截止频率应大于 0 且低于 {(0.5 / h):.6g} Hz")
    cutoff = min(n // 2 - 1, int(n * float(np.float32(cutoff)) * h))
    if cutoff < 1:
        raise ValueError("截止频率太小，当前段的频率分辨率不足")
    spectrum = np.fft.fft(data, n=n)
    spectrum[cutoff : n - cutoff] = 0
    return rounded(np.fft.ifft(spectrum).real[: len(y)] + intercept + slope * np.arange(len(y)))


def interpolate(y, scale):
    """Fourier interpolation. Return only points inside the measured interval."""
    if scale not in (2, 4, 8, 16, 32, 64):
        raise ValueError("插值倍率应为 2、4、8、16、32 或 64")
    if scale * len(y) > 2000000:
        raise ValueError("插值超过两百万点，请减小倍率")
    n = fft_size(len(y))
    data, intercept, slope = endpoint_trend(y)
    freq = np.fft.fft(data, n=n)
    big = np.zeros(n * scale, dtype=complex)
    big[: n // 2] = freq[: n // 2]
    big[-n // 2 :] = freq[n // 2 :]
    size = (len(y) - 1) * scale + 1
    result = (
        np.fft.ifft(big).real[:size] * scale
        + intercept
        + float(np.float32(slope / scale)) * np.arange(size)
    )
    result[::scale] = y
    return result


def native_spectrum(y, component="abs", *, logarithmic=False):
    """21.02 0x456D50, all bins. Round rotations before adding each butterfly.

    A double-precision FFT is appropriate for the regular nonnegative view.
    Its rounding noise near zero can become a false peak after log scaling.
    """
    if component not in ("abs", "real", "imag"):
        raise ValueError("请选择频谱分量")
    if len(y) < 2 or not np.isfinite(y).all():
        raise ValueError("原厂全谱至少需要两个有限输入点")
    n = fft_size(len(y))
    with np.errstate(over="ignore", invalid="ignore"):
        source = np.zeros(n, dtype=np.float32)
        source[: len(y)] = y
        # Bit-reversed input, then progressively longer blocks.
        bits = (2,) * (n.bit_length() - 1)
        z = source.reshape(bits).T.ravel().astype(np.complex64)
        for k in range(1, n.bit_length()):
            h = 1 << (k - 1)
            theta = 6.28318530717959 / (2 * h)
            delta = complex(-2 * math.sin(theta / 2) ** 2, math.sin(theta))
            twiddle = np.empty(h, dtype=np.complex128)
            w = 1 + 0j
            for j in range(h):
                twiddle[j] = w
                w += w * delta
            block = z.reshape(-1, 2 * h)
            rotated = (block[:, h:] * twiddle).astype(np.complex64)
            block[:, h:] = block[:, :h] - rotated
            block[:, :h] += rotated
        z[1:] = z[:0:-1]
        if component == "abs":
            power = z.real.astype(float) ** 2 + z.imag.astype(float) ** 2
            value = np.sqrt(power.astype(np.float32))
        else:
            value = z.real if component == "real" else z.imag
        value = value / np.float32(n)
    if not np.isfinite(value).all():
        raise ValueError("原厂单精度频谱超出数值范围，请使用单边线性频谱")
    if logarithmic:
        # +0x58 applies to every component, including *signed* real/imag.
        # This is neither a decibel scale nor the logarithm of absolute values.
        value = np.log10(np.maximum(value.astype(float), 1e-38)).astype(np.float32)
    return value.astype(float)


def spectrum(y, component="abs"):
    """Return the nonnegative half of the zero-padded FFT, scaled by FFT length."""
    if component not in ("abs", "real", "imag"):
        raise ValueError("请选择频谱分量")
    n = fft_size(len(y))
    z = np.fft.rfft(y, n=n) / n
    return {"abs": np.abs(z), "real": z.real, "imag": z.imag}[component]
