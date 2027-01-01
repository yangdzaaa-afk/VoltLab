"""Two-block, accepted 24-bit FFT measurements in CHI660E 21.02.

The raw data consists of one complete current vector followed by one
complete voltage vector. Ranging trials, control events and rejected
windows are excluded. The point metadata must be supplied independently.
"""

from dataclasses import dataclass
from functools import lru_cache
from math import atan2, cos, isfinite, pi, sin, sqrt

import numpy as np

from voltlab.acquisition.decoders.adc import _check, _integer, single
from voltlab.acquisition.decoders.fft_twiddle import rotor
from voltlab.acquisition.decoders.pulse_adc import Packet

TWO_PI = 6.28318530717959
PI32 = single(pi)
EIS_METHODS = ("IMP", "IMPE", "IMPT")
BANDS = (
    (900000, 0.045),
    (800000, 0.038),
    (700000, 0.028),
    (600000, 0.021),
    (500000, 0.006),
    (400000, 0.004),
    (300000, 0.002),
    (200000, 0.001),
)
SPECTRAL_FIELDS = (
    "频率 / Hz",
    "实际采样率 / Hz",
    "累积除数",
    "电流灵敏度 / (A V⁻¹)",
    "电压放大倍数",
    "目标频点",
    "电流频点",
    "电压频点",
    "电流实分量",
    "电流虚分量",
    "电压实分量",
    "电压虚分量",
    "幅值修正系数",
    "相位 / °",
    "幅值 / Ω",
    "最大电流通道电压 / V",
    "最大电压通道电压 / V",
)


@lru_cache(maxsize=10)
def twiddles(n):
    rev = np.zeros(n, dtype=np.intp)
    idx = np.arange(n)
    stages = []
    step = 2
    while step <= n:
        rev = (rev << 1) | (idx & 1)
        idx >>= 1
        angle = TWO_PI / step
        da = -2 * sin(angle / 2) ** 2
        db = sin(angle)
        c = np.empty(step // 2)
        s = np.empty(step // 2)
        for j, (a, b) in enumerate(rotor(da, db, step // 2)):
            c[j], s[j] = a, b
        stages.append((step, c, s))
        step *= 2
    return rev, stages


def spectrum(data):
    """Butterflies with float32 temporary stores and double twiddles."""
    values = np.asarray(data, dtype=np.float32)
    n = values.size
    if values.ndim != 1 or n < 4 or n > 65536 or n & (n - 1) or not np.isfinite(values).all():
        raise ValueError("FFT 需要长度为 2 的幂的有限序列")
    rev, stages = twiddles(n)
    re = values[rev]
    im = np.zeros(n, dtype=np.float32)
    for step, cs, sn in stages:
        m = step // 2
        r = re.reshape(-1, step)
        i = im.reshape(-1, step)
        u = np.float32(cs * r[:, m:] - sn * i[:, m:])
        v = np.float32(cs * i[:, m:] + sn * r[:, m:])
        r[:, m:] = r[:, :m] - u
        i[:, m:] = i[:, :m] - v
        r[:, :m] += u
        i[:, :m] += v
    re[1:] = re[:0:-1].copy()
    im[1:] = im[:0:-1].copy()
    return re, im


def strongest(re, im, center):
    if not 1 <= center < len(re) - 1:
        raise ValueError("频点附近没有足够的相邻点")
    a = re[center - 1 : center + 2].astype(float)
    b = im[center - 1 : center + 2].astype(float)
    powers = np.float32(a * a + b * b)
    high = powers.max()
    matches = np.flatnonzero(powers == high)
    if high <= 0 or len(matches) != 1:
        raise ValueError("三个频点中没有唯一可用的最大分量，不能沿用上一读数")
    j = int(matches[0])
    return center + j - 1, float(a[j]), float(b[j])


def target(method, n, freq, period):
    """Return selected bin, effective clock, reverse-phase flag."""
    freq = single(freq)
    dt = single(period)
    rate = single(1 / dt)
    folded = rate
    if method == "IMP":
        m = 1
        while freq > folded:
            folded *= 2
            m *= 2
        freq_bin = int(min(freq, folded - freq) / (folded / n) + 0.5) * m
    else:
        f = freq if freq < rate / 2 else abs(single(freq - rate))
        freq_bin = int(f * n * dt + 0.5)
    # 75C205 folds the highest IMPT branch about the ADC rate. The
    # original uses the same reverse-phase flag above and below this fold.
    high_alias = method == "IMPT" and n == 2048 and 100000 < freq <= 1000000 and freq < 2 * rate
    if not 1 <= freq_bin < n - 1 or (method != "IMP" and freq >= rate and not high_alias):
        raise ValueError("频率在本分支没有有效的相邻频点")
    return freq_bin, rate, freq >= folded / 2


def impedance(current, voltage, reverse, freq, correction):
    _, a, b = current
    _, c, d = voltage
    amp1 = single(sqrt(single(a * a + b * b)))
    amp2 = single(sqrt(single(c * c + d * d)))
    if not amp1 or not amp2:
        raise ValueError("电流或电压频率分量为零")
    mag = single(amp2 / amp1)
    p1 = single(single(atan2(b, a)) * 180 / PI32)
    p2 = single(single(atan2(d, c)) * 180 / PI32)
    phase = single(p1 - p2 if reverse else p2 - p1)
    factor = 0.0
    if correction:
        factor = next((single(v) for threshold, v in BANDS if single(freq) > threshold), 0.0)
        if factor:
            if not c:
                raise ValueError("高频幅值修正缺少电压实分量")
            factor = single(factor * min(1.0, a / c / 10.0))
            mag = single((1.0 + factor) * mag)
    if phase > 180:
        phase = single(phase - 360.0)
    if phase < -180:
        phase = single(phase + 360.0)
    phi = single(phase / 180 * PI32)
    re = single(single(cos(phi)) * mag)
    im = single(single(sin(phi)) * mag)
    if not all(map(isfinite, (re, im, factor))):
        raise ValueError("阻抗分量超出范围")
    return re, im, factor, phase, single(sqrt(single(re * re + im * im)))


def vector(packet, divider, span, zero, gain):
    raw = np.frombuffer(packet, dtype=np.uint8).reshape(-1, 3)
    counts = raw[:, 0] + (raw[:, 1].astype(np.uint32) << 8) + (raw[:, 2].astype(np.uint32) << 16)
    averaged = np.float32(counts.astype(float) / divider)
    centered = np.float32((averaged.astype(float) - 32768) * span / 32768 - single(zero))
    return np.float32(centered.astype(float) / single(gain))


@dataclass(frozen=True)
class Window:
    method: str
    mode: str
    length: int
    n: int
    full_scale: float
    adc_zero: float
    adc_gain: float
    second_scale: float
    second_zero: float
    second_gain: float
    settings: tuple

    def __post_init__(self):
        if self.method not in EIS_METHODS or self.mode != "fft24":
            raise ValueError("未核对的阻抗接收分支")
        _integer(self.n, "窗长", 16, 16384)
        if self.n & (self.n - 1):
            raise ValueError("窗长应为 2 的幂")
        _integer(self.length, "阻抗点数", 1, min(10000, 128 * 1024 * 1024 // self.size))
        for span, zero, gain in [
            (self.full_scale, self.adc_zero, self.adc_gain),
            (self.second_scale, self.second_zero, self.second_gain),
        ]:
            if span not in (2.5, 10.0):
                raise ValueError("不支持的 ADC 满标度")
            _check(zero, "ADC 零点", -span, span)
            _check(gain, "ADC 增益", 1.0e-6, 1.0e6)
        if type(self.settings) not in (list, tuple) or len(self.settings) not in (1, self.length):
            raise ValueError("请按点给出频率、单次采样间隔、累积除数、灵敏度和电压放大倍数")
        for row in self.settings:
            if type(row) not in (list, tuple) or len(row) != 5:
                raise ValueError("阻抗测量条件不完整")
            f, dt, div, sens, amp = row
            _check(f, "频率", 1.0e-9, 1.0e8)
            _check(dt, "单次采样间隔", 1.0e-12, 1.0e9)
            _integer(div, "累积除数", 1, 2**32 - 1)
            _check(sens, "灵敏度", 1.0e-15, 10.0)
            _check(amp, "电压放大倍数", 1.0e-6, 1.0e6)
            target(self.method, self.n, f, dt)
        object.__setattr__(self, "settings", tuple(map(tuple, self.settings)))

    @property
    def size(self):
        return self.n * 6

    def sample(self, raw, index, charge):
        if len(raw) != self.size:
            raise ValueError("阻抗窗缺少电流或电压分量")
        f, dt, div, sens, amp = self.settings[index - 1 if len(self.settings) > 1 else 0]
        center, rate, reverse = target(self.method, self.n, f, dt)
        cut = self.n * 3
        i = vector(raw[:cut], div, self.full_scale, self.adc_zero, self.adc_gain)
        v = vector(raw[cut:], div, self.second_scale, self.second_zero, self.second_gain)
        current = strongest(*spectrum(np.float32(-i.astype(float) * single(sens))), center)
        voltage = strongest(*spectrum(np.float32(v.astype(float) / single(amp))), center)
        re, im, factor, phase, mag = impedance(current, voltage, reverse, f, self.method == "IMP")
        aux = (
            f,
            rate,
            div,
            sens,
            amp,
            center,
            current[0],
            voltage[0],
            *current[1:],
            *voltage[1:],
            factor,
            phase,
            mag,
            float(np.abs(i).max()),
            float(np.abs(v).max()),
        )
        return Packet(index, (), (), (re, im), single(sens), None, None, None, aux)
