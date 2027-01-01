"""Low-frequency phase integration for calibrated impedance measurements.

The 660E returns four phase sums per input, followed by two coarse current
bounds. The raw reply is 50 bytes regardless of integration length. Never
synthesize an FFT waveform from these summaries.
"""

import math
import struct
from dataclasses import dataclass, field
from functools import lru_cache

from ..decoders.adc import single
from ..ocpt_run import _packet
from . import imp_range
from .alternating import WAVE_QUERY
from .common import SENSITIVITY

BANDS = (
    (10, 100, 5),
    (10, 100, 10),
    (1, 10, 5),
    (1, 10, 10),
    (1, 100, 5),
    (1, 100, 10),
    (1, 1000, 5),
    (1, 80000, 5),
    (1, 80000, 10),
    (0.1, 1, 5),
    (0.1, 1, 10),
    (0.1, 100, 5),
    (0.1, 80000, 5),
    (0.1, 80000, 10),
)
SHORT = 4096
LONG = 61440
LENGTH = 50
WAVE_ID = 212
CLOCK = 100_000_000
FILTERS = ((_packet(116, 3), 5), (_packet(118, 3), 100))
SLOW_FILTERS = ((_packet(116, 5), 5), (_packet(118, 5), 100))


def synchronized(frequency, hz=50):
    # 21.02, 7A2220. Match a full number of mains periods. The
    # device timer is then programmed from this adjusted frequency.
    if type(hz) is not int or hz not in (50, 60) or not 0 < frequency <= 100:
        raise ValueError("请核对积分频率和 50 / 60 Hz 工频")
    period = single(1 / hz)
    if frequency > 5:
        best = 100.0
        for periods in range(hz, 2 * hz):
            duration = single(periods * period)
            turns = single(duration * frequency)
            lower = int(turns)
            for cycles in (lower, lower + 1):
                error = abs(turns - cycles)
                if error < best:
                    best = error
                    n = cycles
                    span = duration
        return single(n / span), n
    turns = single(1 / (period * frequency))
    blocks = int(turns / 4) * 4
    if turns - blocks > 2:
        blocks += 4
    adjusted = single(1 / (blocks * period))
    return adjusted, int(adjusted) + 1


@dataclass(frozen=True)
class Integration:
    frequency: float
    n: int
    nominal: float | None = field(default=None, kw_only=True)
    native_cycles: int | None = field(default=None, kw_only=True)
    integrated = True
    interleaved = False
    high = False
    word = 0
    prescale = 1
    size = LENGTH

    @property
    def ticks(self):
        return int(CLOCK / (self.n * self.frequency))

    @property
    def synthesized(self):
        return CLOCK / (self.n * self.ticks)

    @property
    def divider(self):
        return max(1, self.ticks // 200)

    @property
    def cycles(self):
        if self.native_cycles is not None:
            return self.native_cycles
        return max(1, int(self.frequency + 0.5))

    @property
    def timeout(self):
        return self.cycles / self.synthesized + 3.0

    def request(self):
        return _packet(
            53,
            self.n,
            self.n // 4,
            self.cycles,
            self.divider,
            0,
            65536 - self.ticks,
            0,
            0,
            0,
            0,
            65336,
            SHORT if self.n == LONG else 0,
        )

    def steps(self, previous, dc_word=32768, *, code=4):
        if previous and previous.interleaved:
            yield _packet(98, 0, 0, previous.prescale, previous.word, 0, 0, 0), 0
            yield _packet(9, 1, 1), 5
            yield from FILTERS
        elif previous and previous.n != self.n:
            yield from SLOW_FILTERS
        yield from imp_range.manual(self, code)
        if self.n == SHORT:
            yield from FILTERS
        yield _packet(5, dc_word, 1), 2
        yield _packet(123, 0, 1, 1), 5
        yield self.request(), 0


def tones(low, high, density):
    if high <= 100:
        yield Integration(float(high), LONG if high == 1 else SHORT)
    for scale in (10, 1, 0.1):
        if scale < low or scale >= high:
            continue
        for j in reversed(range(density)):
            f = single(single(10 ** (j / density)) * single(scale))
            yield Integration(f, LONG if scale < 1 else SHORT)


@lru_cache(maxsize=1)
def tables():
    # The peak voltage equals the requested 5 mV RMS divided by sqrt(1/2).
    amplitude = single(single(0.005) / single(0.70710678))
    unit = single(0.01 / 32768)
    pi = single(math.pi)
    result = []
    for n, count, offset in ((SHORT, SHORT + 100, 0), (LONG, LONG, SHORT)):
        values = [
            int(single(single(math.sin(single(j / n * 2 * pi))) * amplitude) / unit + 32768.001)
            for j in range(count)
        ]
        if (min(values), max(values)) != (9597, 55938):
            raise ValueError("阻抗正弦表幅度异常")
        result.append((_packet(23, count, offset, WAVE_ID), struct.pack(f"<{count}H", *values)))
    return tuple(result)


def prepare(link):
    current = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
    info = link.trace["wave"] = dict(previous=current, selected=WAVE_ID, replies=[])
    if current == WAVE_ID:
        return
    # Both writes use the same ID. Complete the pair before accepting a
    # cancellation, then verify the reported ID before requesting any data.
    for header, data in tables():
        reply = link.request(header, table=data, size=1, timeout=2.0 + len(data) / 11520)
        info["replies"].append(reply[0])
    after = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
    info["verified"] = after
    if after != WAVE_ID:
        raise IOError("阻抗正弦表编号不符，已取消采集")


def counts(raw, tone):
    if len(raw) != LENGTH:
        raise ValueError("阻抗相位累加数据长度不符")
    q = tuple(int.from_bytes(raw[i : i + 6], "little") for i in range(0, 48, 6))
    if max(q) > 65535 * tone.divider * tone.cycles * (tone.n // 4):
        raise ValueError("阻抗相位累加值超出范围")
    return q


def reading(q, tone, gain):
    result = []
    for j, total in enumerate(q):
        if j == 0:
            # 7C9E40 stores the running sum after each byte. The other
            # three accumulators are rounded once by 4318F0.
            value = 0.0
            for shift in range(0, 48, 8):
                value = single(value + (total & (255 << shift)))
        else:
            value = single(total)
        result.append(single((value / tone.divider / (tone.n // 4) - 32768) * 10 / 32768 / 4 / gain))
    return tuple(result)


def components(values):
    a, b, c, d = values
    return single(a + b - c - d), single(a - b - c + d)


def validate(raw, tone, calibration, *, external=False, limits=None, code=4):
    scale = imp_range.manual_sensitivity(code)
    if code != 4 and (not external or limits is None):
        raise ValueError("非默认相位量程需要独立样品保护条件")
    q = counts(raw, tone)
    _, z1, g1, z2, g2 = calibration
    i = reading(q[:4], tone, g1)
    v = reading(q[4:], tone, g2)
    # Division by the actual cycle count belongs in the physical range
    # check. The original numerical path cancels that common factor in
    # V/I *after* single-precision summation and subtraction.
    full = tone.divider * tone.cycles * (tone.n // 4)

    def peak(values, z, g):
        return max(abs(((x / full - 32768) * 10 / 32768 - z) / g) for x in values)

    peak_i = peak(q[:4], z1, g1)
    peak_v = peak(q[4:], z2, g2)
    if limits is not None:
        # The lock-in receiver supplies phase sums, not instantaneous I/V.
        # The two extremum bytes guard the current input independently.
        i_ac = math.hypot(*components(i)) * scale / tone.cycles
        v_ac = math.hypot(*components(v)) / (100 * tone.cycles)
        if (
            raw[48] < raw[49]
            or max(abs(x - 128) for x in raw[48:]) > 12
            or max(peak_i, peak_v) >= 9.8
            or max(peak_i * scale, i_ac) >= limits.current
            or max(peak_v / 100, v_ac) >= limits.headroom
        ):
            raise IOError("相位累加窗超出电流、电位或 ADC 有效范围")
        return q, i, v, peak_i, peak_v
    if raw[48] < raw[49] or max(abs(x - 128) for x in raw[48:]) > 12 or peak_i >= 1.0 or peak_v >= 9.8:
        raise IOError("外接 WE1 相位采样超出 ADC/电流检查窗，已中止"
                      if external else "内置电阻相位采样超出预期，已中止")
    if external:
        # Existing WE1 limits: 100 µA and 0.05 V. Four ADC accumulators
        # contain phase averages, not instantaneous peak samples; retain
        # the original raw extrema guard and also bound the reconstructed
        # fundamental per cycle, rather than incorrectly using accumulated
        # (multi-cycle) amplitude as a physical instantaneous voltage.
        i_amplitude = math.hypot(*components(i)) * SENSITIVITY / tone.cycles
        v_amplitude = math.hypot(*components(v)) / (100 * tone.cycles)
        if peak_v >= 5.0 or i_amplitude >= 100e-6 or v_amplitude >= 0.05:
            raise IOError("外接 WE1 相位采样超出 100 µA 或 0.05 V 检查窗")
    return q, i, v, peak_i, peak_v


def sample(raw, index, tone, calibration, *, external=False, limits=None, code=4):
    from ..decoders.fft_adc import impedance
    from ..decoders.pulse_adc import Packet

    q, i, v, peak_i, peak_v = validate(
        raw, tone, calibration, external=external, limits=limits, code=code
    )
    scale = imp_range.manual_sensitivity(code)
    current = tuple(single(-x * scale) for x in components(i))
    voltage = tuple(single(x / 100) for x in components(v))
    re, im, factor, phase, mag = impedance((0, *current), (0, *voltage), False, tone.frequency, False)
    # FFT indices are one-based in these plans. 0 marks non-FFT measurements.
    aux = (
        tone.frequency,
        CLOCK / tone.ticks,
        tone.divider,
        scale,
        100.0,
        0,
        0,
        0,
        *current,
        *voltage,
        factor,
        phase,
        mag,
        peak_i,
        peak_v,
    )
    return Packet(index, q, (*i, *v), (re, im), scale, None, None, None, aux), ()
