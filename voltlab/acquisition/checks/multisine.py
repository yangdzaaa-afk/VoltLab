"""Offline IMP FT segments from CHI660E 21.02 (70820A -> 7B2FA0).

Only the fixed-range slot 56 portion. No device setup, pilot, live dispatch
or exit acknowledgement. A segment is atomic even though it yields 12 points.
"""

import math
import struct
from dataclasses import dataclass

import numpy as np

from ..decoders.adc import _check, _integer, single
from ..decoders.fft_adc import spectrum
from ..requests import packet
from . import dac, imp_range
from .common import _finish
from .fourier import carrier

BINS = (99, 83, 68, 56, 47, 38, 32, 26, 22, 18, 15, 12)
_PHASES = (75, 282, 145, 211, 47, 345, 184, 258, 310, 106, 324, 12)
# The multisine selector differs from the sequential IMP selector.
_WORDS = (
    (1, 33, 34, 35, 51, 52, 116, 117, 118, 119, 120, 121),
    (1, 2, 66, 67, 68, 100, 101, 117, 118, 119, 120, 121),
    (1, 2, 3, 4, 68, 69, 101, 102, 118, 119, 120, 121),
)


def _peak(mv):
    _check(mv, "交流幅值 / mV", 1, 10)
    peak = single(single(mv / 1000) / single(0.70710678))
    carrier(single(8 * peak), 1.0)
    return peak


def tables(amplitude_mv, factors):
    """Compile the cache-miss images. Equal slot 67 IDs do not establish equality."""
    peak = _peak(amplitude_mv)
    band, _ = carrier(single(8 * peak), 1.0)
    if len(factors) != 4:
        raise ValueError("需要四档 DAC 校准系数")
    factor = factors[band - 2]
    _check(factor, "DAC 校准", 0.9, 1.1)
    _, unit = carrier(single(8 * peak), single(factor))
    key = int(peak * 70000 + single(0.1))
    # 7B36E4..7B372D accumulates each term through a binary32 store.
    step, degree = single(0.0012271845480427146), single(math.pi / 180)
    mixed = [0.0] * 5121
    for k, phase in zip(BINS, _PHASES, strict=True):
        for j, v in enumerate(mixed, 1):
            s = single(math.sin(single(j * k * step + phase * degree)))
            mixed[j - 1] = single(v + peak * s)
    pilot = [
        single(single(math.sin(single(j / 5120 * 2 * single(math.pi)))) * peak) for j in range(1, 5221)
    ]
    result = []
    for offset, data in ((0, mixed), (23232, pilot), (65534, [0] * 2), (32766, [0] * 4)):
        words = [int(32768.001 - x / unit) for x in data]
        if not 0 <= min(words) <= max(words) <= 65535:
            raise ValueError("多频激励表越界")
        result.append((packet(23, len(data), offset, key), struct.pack(f"<{len(data)}H", *words)))
    return tuple(result)


@dataclass(frozen=True)
class Segment:
    band: int
    density: int
    code: int
    amplitude_mv: float

    def __post_init__(self):
        _integer(self.band, "FT 频段", 1, 3)
        _integer(self.density, "FT 累积设置", 1, 10)
        _integer(self.code, "FT 手动量程", 1, 12)
        _peak(self.amplitude_mv)

    @property
    def frequencies(self):
        return tuple(single(k * 10 ** (4 - self.band) / single(1.024)) for k in BINS)

    @property
    def n(self):
        return 512 if self.band == 1 else 1024

    @property
    def repeats(self):
        return (8 * self.density, 7) if self.band == 1 else (self.density, 1)

    @property
    def divisors(self):
        return tuple(r * (126, 63, 15)[self.band - 1] for r in self.repeats)

    @property
    def voltage_gain(self):
        level = single(single(self.amplitude_mv / 1000) / single(0.707))
        return 100 if level < 0.0015 else 10

    def steps(self, mv, ratio):
        """(request, ordered waits in ms, response bytes) after the pilot."""
        _check(mv, "偏置 / mV", -1000, 1000)
        hi, lo = dac.bias(mv / 1000, ratio)
        b = self.band
        word = _WORDS[b - 1][self.code - 1]
        corner = max(0, 3 + b - (word & 15))
        steps = [
            (packet(116, b), (5,), 0),
            (packet(118, b), (100,), 0),
            (packet(120, word), (5, 20), 0),
            (packet(6, b, corner, b), (100,), 0),
        ]
        if b < 3:
            steps.append((packet(9, 1, 1), (5,), 0))
        small = int(self.voltage_gain == 100)
        for index, repeat in enumerate(self.repeats):
            if index:
                steps.extend(
                    (
                        (packet(48), (), 0),
                        (packet(11, hi), (2,), 0),
                        (packet(8, small, 1, 0) if b == 1 else packet(8, 0, small, 1), (5,), 0),
                    )
                )
            words = [0] * 37
            words[:3] = [32768, hi, lo]
            words[7:10] = [word & 15, (word >> 4) & 1, 65536 - 2 * 10**b]
            words[15], words[17], words[18] = (125, 62, 14)[b - 1], self.n, repeat
            words[21:25] = [16 if b == 3 else 1, 4 if b == 3 else 0, 1, (127, 64, 16)[b - 1]]
            words[25] = int(mv < 0)
            words[29:31] = [10 if b == 1 else 5, 5120]
            words[33] = 4
            steps.append((packet(56, *words), (), 4 * self.n))
        reset = word & ~16
        steps.extend(
            (
                (packet(120, reset), (5,), 0),
                (packet(47), (), 0),
                (packet(11, 32768), (2,), 0),
                (packet(120, word), (5,), 0),
            )
        )
        return tuple(steps)

    def probe(self, mv, ratio):
        """Slot 52 extrema probe only. Selection and subsequent retries are separate."""
        request = next(p for p, _, size in self.steps(mv, ratio) if size)
        words = list(struct.unpack_from("<37H", request, 4))
        words[15], words[18], words[24] = 1, 32766, 3 if self.band == 1 else 2
        return packet(52, *words)

    def decode(self, raw, gain):
        """7B5232/7B55EE and siblings use the same ADC gain for both reads."""
        _check(gain, "ADC 增益", 1e-6, 1e6)
        if len(raw) != 8 * self.n:
            raise ValueError("FT 需要整段电流和电压原码")
        vectors = []
        for i, (data, div) in enumerate(
            zip(np.frombuffer(raw, "<u4").reshape(2, self.n), self.divisors, strict=True)
        ):
            if np.any(data > 65535 * div):
                raise ValueError("FT 累积原码越界")
            values = (data.astype(np.float32).astype(float) / div - 32768) * 10 / 32768
            if i == 0:
                values *= -imp_range.manual_sensitivity(self.code)
            else:
                values /= self.voltage_gain
            vectors.append(spectrum(np.float32(np.float32(values).astype(float) / single(gain))))
        (ir, ii), (vr, vi) = vectors
        points = []
        for f, k in zip(self.frequencies, BINS, strict=True):
            a, b, c, d = (float(x[k]) for x in (ir, ii, vr, vi))
            den = a * a + b * b
            if not den or not (c or d):
                raise ValueError("FT 指定频点缺少有效分量")
            points.append((f, single((c * a + d * b) / den), single((d * a - c * b) / den)))
        return tuple(points)


def segments(low, high, density, code, amplitude_mv, *, mode):
    """Native FT includes whole bands, even beyond the requested cutoffs."""
    if mode != "multisine":
        raise ValueError("仅适用于 IMP 多频 FT")
    _check(low, "低频 / Hz", 100, 10000)
    _check(high, "高频 / Hz", 100, 80000)
    if single(low) >= single(high):
        raise ValueError("FT 频率区间无效")
    active = (
        single(high) > 10000.009765625,
        single(high) > 1000 and single(low) < 10000,
        single(high) > 100 and single(low) < 1000,
    )
    if not any(active):
        raise ValueError("没有可用 FT 频段")

    def select(value, band):
        if isinstance(value, (list, tuple)):
            if len(value) != 11:
                raise ValueError("IMP 分段设置应覆盖 11 个频段")
            return value[band]
        return value

    return tuple(
        Segment(i, select(density, i), select(code, i), amplitude_mv)
        for i, on in enumerate(active, 1)
        if on
    )


def replay(bands, blocks, gain, *, stopped):
    """Return accepted points and unconsumed raw blocks from delimited slot 56 replies.

    A stop flag during the last ADC read can reject even a full-sized block.
    Keep that entire segment out of the FFT. The caller supplies the observed
    stop state, never inferred from a short or missing reply.
    """
    if type(stopped) is not bool or not bands or not 0 < len(blocks) <= 2 * len(bands):
        raise ValueError("FT 接收记录与计划不符")
    if not stopped and len(blocks) != 2 * len(bands):
        raise ValueError("FT 正常结束缺少接收块")
    completed = (len(blocks) - int(stopped)) // 2
    points = []
    for i, block in enumerate(blocks):
        size = 4 * bands[i // 2].n
        if not isinstance(block, bytes) or len(block) > size:
            raise ValueError("FT 接收块格式或长度错误")
        if len(block) != size and not (stopped and i == len(blocks) - 1):
            raise ValueError("FT 接收块不完整")
        if i % 2 and i // 2 < completed:
            points.extend(bands[i // 2].decode(blocks[i - 1] + block, gain))
    return tuple(points), tuple(blocks[2 * completed :])


def finish(*, stopped):
    """Observed tail after slot 56 completion or the native 19A8 stop branch."""
    if type(stopped) is not bool:
        raise ValueError("需要明确 FT 停止状态")
    end = _finish()
    off = (packet(9, 1, 1), (5,), 0)
    return (() if stopped else (off, off)) + (
        (packet(11, 32768), (2,), 0),
        (packet(1), (17, 100) if stopped else (17,), 0),
        *((data, (ms,) if ms else (), 0) for data, ms in end[:-1]),
        (packet(98, 0, 0, 1, 5368, 0, 0, 0), (), 0),
        (end[-1][0], (), 0),
    )
