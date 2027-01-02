"""Low-frequency phase integration for calibrated impedance measurements.

The 660E returns four phase sums per input, followed by two coarse current
bounds. The raw reply is 50 bytes regardless of integration length. Never
synthesize an FFT waveform from these summaries.
"""

import math
import struct
from dataclasses import dataclass, field
from functools import lru_cache
from hashlib import sha256

from voltlab.data.impedance_bands import expand

from ..decoders.adc import single
from ..ocpt import _clock
from ..ocpt_run import _packet
from . import fft_clock, imp_range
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
    if type(hz) is not int or hz not in (50, 60) or not 0 < frequency <= 100.01:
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
    decade: int = field(default=0, kw_only=True, compare=False)
    multiplier: int = field(default=1, kw_only=True)
    integrated = True
    interleaved = False
    high = False
    fast = False
    word = 0
    prescale = 1
    size = LENGTH

    @property
    def period(self):
        # Both products are stored in binary32 before the shared 74E640 timer.
        return single(1 / single(self.n * self.frequency))

    @property
    def ticks(self):
        reload, prescale, factor = _clock(self.period)
        return (65536 - reload) * (12 if prescale in (1, 3) else 1) * (factor or 1)

    @property
    def synthesized(self):
        return CLOCK / (self.n * self.ticks)

    @property
    def adc_ticks(self):
        # The last two receivers slow the ADC gate to fit the 16-bit
        # divider. Use the receiver index, not the retuned frequency.
        return 4000 if self.decade == 7 else 400 if self.decade == 6 else 200

    @property
    def divider(self):
        return max(1, int(self.period / single(self.adc_ticks / CLOCK)))

    @property
    def filters(self):
        if self.n == SHORT:
            return FILTERS
        if self.decade <= 3:
            return SLOW_FILTERS
        band = 6 if self.decade == 4 else 7
        return ((_packet(116, band), 5), (_packet(118, band), 100))

    @property
    def drive_wait_ms(self):
        return 5 + (1000 if self.decade == 7 else 100 if self.decade >= 4 else 0)

    def check_capacity(self):
        # One little-endian 48-bit sum per quadrant. A high cycle setting
        # can fit the request yet wrap a real, in-range full-scale reading.
        maximum = ((1 << 48) - 1) // (65535 * self.divider * (self.n // 4))
        if self.cycles > maximum:
            raise ValueError(
                f"{self.frequency:.7g} Hz 的 {self.cycles} 周期可能溢出 48 位累加器，"
                f"本频点最多 {maximum} 周期。请调整该频段的周期数或下限。"
            )

    @property
    def cycles(self):
        # 79A06A..79A126: round a single window first (or synchronize
        # its clock). Only then multiply by the per-decade averaging factor.
        base = self.native_cycles if self.native_cycles is not None else max(1, int(self.frequency + 0.5))
        return base * self.multiplier

    @property
    def timeout(self):
        return self.cycles / self.synthesized + 3.0

    @staticmethod
    def excitation(amplitude_mv):
        return excitation(amplitude_mv)

    def request(self):
        self.check_capacity()
        reload, prescale, factor = _clock(self.period)
        return _packet(
            53,
            self.n,
            self.n // 4,
            self.cycles,
            self.divider,
            0,
            reload,
            prescale,
            factor or 0,
            0,
            0,
            65536 - self.adc_ticks,
            SHORT if self.n == LONG else 0,
        )

    def steps(self, previous, dc_word=32768, *, code=4, amplitude_mv=5):
        if previous and not previous.integrated:
            yield previous.stop_drive(amplitude_mv), 0
            yield _packet(9, 1, 1), 5
            yield from self.filters
        elif previous and (previous.n != self.n or self.decade >= 4 and previous.decade != self.decade):
            yield from self.filters
        yield from imp_range.manual(self, code)
        if self.n == SHORT:
            yield from FILTERS
        yield _packet(5, dc_word, 1), 2
        yield self.excitation(amplitude_mv).mux, self.drive_wait_ms
        yield self.request(), 0


def on_mains(tone, line_hz):
    """The clock is chosen before the gain for this point, using the previous selector."""
    adjusted, cycles = synchronized(tone.frequency, line_hz)
    return Integration(
        adjusted,
        tone.n,
        native_cycles=cycles,
        nominal=tone.frequency,
        decade=tone.decade,
        multiplier=tone.multiplier,
    )


def tracked(tone, index, previous_code, line_hz):
    if index and tone.integrated and previous_code > 7:
        return on_mains(tone, line_hz)
    return tone


def tones(
    low,
    high,
    density,
    *,
    preceding=False,
    code=4,
    previous_code=None,
    line_hz=50,
    adaptive=False,
    average=1,
    sub_hz=1,
    lower_cycles=(1, 1, 1, 1),
):
    # 799C9E/79AFCB/79C2AA. The native phase integrator compares its
    # stored frequency with the floor only after publishing each point.
    bands = (
        (10, 10.01, 99.9, SHORT),
        (1, 1.01, 9.99, SHORT),
        (0.1, 0.101, 0.999, LONG),
        (0.01, 0.0101, 0.0999, LONG),
        (0.001, 0.00101, 0.00999, LONG),
        (0.0001, 0.000101, 0.000999, LONG),
        (0.00001, 0.0000101, 0.0000999, LONG),
    )
    cycles = (*expand(average, 2), sub_hz, *lower_cycles)
    points = expand(density, len(bands))
    # Selection follows the actual preceding point, skipping omitted decades.
    selectors = expand(code, len(bands))
    gain = selectors[0] if previous_code is None else previous_code
    for band, (scale, start, floor, n) in enumerate(bands, 1):
        if not points[band - 1] or high <= start or low >= floor:
            continue
        for f in fft_clock.decade(scale, high, points[band - 1]):
            # 79A0CA, 79B3A9 and 79C69B test the preceding selector.
            # The first window on a phase-only sweep uses the initial gain.
            t = Integration(f, n, decade=band, multiplier=cycles[band - 1])
            alternate = on_mains(t, line_hz) if preceding and (adaptive or gain > 7) else t
            gain = selectors[band - 1]
            if adaptive:
                t.check_capacity()
            else:
                t = alternate
            alternate.check_capacity()
            yield t
            # For auto, reserve enough slots for both possible clocks.
            # The operator's floor applies to the actual accepted point.
            if max(t.frequency, alternate.frequency) < low:
                return
            preceding = True


@dataclass(frozen=True)
class PhaseDrive:
    peak: float
    band: int
    identifier: int
    gain: float

    @property
    def mux(self):
        return _packet(123, int(self.gain >= 1000), int(self.gain >= 100), int(self.gain >= 10))


def excitation(mv):
    if type(mv) not in (float, int) or not 0.01 <= mv <= 1500:
        raise ValueError("相位积分交流有效值应在 0.01 至 1500 mV 之间")
    rms = single(mv / 1000)
    # The original uses different single-precision divisors for the
    # generator and the receiving amplifier. They differ near a crossover.
    peak = single(rms / single(0.70710678))
    level = single(rms / single(0.707))
    gain = 1000.0 if level < 0.0015 else 100.0 if level < 0.015 else 10.0 if level < 0.15 else 1.0
    band, _ = _carrier(peak, 1.0)
    return PhaseDrive(peak, band, int(peak * 30000 + single(0.1)), gain)


def _carrier(peak, factor):
    from .fourier import carrier

    if peak > 0.58:
        return 1, single(0.0001)
    return carrier(peak, factor, native_gap=True)


@dataclass(frozen=True)
class Wave:
    drive: PhaseDrive
    factor: float | None
    peak: float
    digest: str
    tables: tuple = field(repr=False)

    def verification(self):
        return dict(band=self.drive.band, factor=self.factor, peak_V=self.peak, sha256=self.digest)


@lru_cache(maxsize=4)
def waveform(mv, calibration=None, *, fixed=False):
    drive = excitation(mv)
    if drive.band != 1 and (type(calibration) not in (int, float) or not 0.9 <= calibration <= 1.1):
        raise ValueError("阻抗交流输出缺少有效校准")
    _, unit = _carrier(drive.peak, calibration if drive.band != 1 else 1.0)
    pi = single(math.pi)
    result = []
    peak = 0.0
    digest = sha256()
    # IMPE/IMPT never address the sweep-only long oscillator bank.
    banks = [(SHORT, SHORT + 100, 0)]
    if not fixed:
        banks.append((LONG, LONG, SHORT))
    for n, count, offset in banks:
        values = [
            int(single(single(math.sin(single(j / n * 2 * pi))) * drive.peak) / unit + 32768.001)
            for j in range(count)
        ]
        lo, hi = min(values), max(values)
        if not 0 <= lo < 32768 < hi <= 65535:
            raise ValueError("阻抗正弦表幅度异常")
        peak = max(peak, max(32768 - lo, hi - 32768) * unit)
        header = _packet(23, count, offset, drive.identifier)
        data = struct.pack(f"<{count}H", *values)
        digest.update(header)
        digest.update(data)
        result.append((header, data))
    return Wave(drive, calibration, peak, digest.hexdigest(), tuple(result))


def tables():
    """Historical 5 mV diagnostic image, never a sample calibration fallback."""
    return waveform(5, 1.0).tables


def bound_wave(mv, record, headroom, *, fixed=False):
    from ..calibration import checked_record

    band = excitation(mv).band
    dac = checked_record(record)["dac"]
    factor = None
    if band != 1:
        selected = dac[band - 2]
        if not selected["valid"] or selected["band"] != band:
            raise ValueError("本机阻抗交流输出校准无效")
        factor = selected["factor"]
    wave = waveform(mv, factor, fixed=fixed)
    if not wave.peak < headroom:
        raise ValueError("校准后阻抗正弦表峰值超出实际电位保护窗口")
    return wave


def prepare(link, wave=None):
    current = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
    selected = WAVE_ID if wave is None else wave.drive.identifier
    info = link.trace["wave"] = dict(previous=current, selected=selected, replies=[])
    if wave is None and current == selected:
        return
    # Slot 67 returns a rounded amplitude, not the table contents. Different
    # RMS settings and DAC calibrations can have the same ID (including 0).
    if wave is not None:
        info.update(wave.verification())
    # All banks use the same ID. Complete the upload before accepting a
    # cancellation, then verify the reported ID before selecting the relay.
    for header, data in tables() if wave is None else wave.tables:
        reply = link.request(header, table=data, size=1, timeout=2.0 + len(data) / 11520)
        info["replies"].append(reply[0])
    after = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
    info["verified"] = after
    if after != selected:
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


def phase_current_bound(extrema, calibration, code):
    """Bound the absolute input current from slot 53's max/min ADC high bytes."""
    upper, lower = extrema
    if upper < lower:
        raise IOError("相位累加窗电流极值顺序异常")
    span, zero, gain, _, _ = calibration
    # 21.02 7B2979..7B29C1: each byte is the top 8 bits of a
    # 16-bit code. Include the entire unreported upper bucket here.
    low_v = (lower * 256 - 32768) * span / 32768
    high_v = (upper * 256 + 255 - 32768) * span / 32768
    # 79A4D5 and 79AAD1: the 0.1 A/V input uses a lower overload
    # threshold. An overload must not silently switch a manual range.
    limit = 2.4 if code == 1 else 9.5
    if max(abs(low_v), abs(high_v)) >= limit:
        raise IOError("相位累加窗电流极值超出 ADC 有效范围")
    scale = imp_range.manual_sensitivity(code)
    return max(abs(low_v - zero), abs(high_v - zero)) * scale / gain


def validate(raw, tone, calibration, *, external=False, limits=None, code=4, voltage_gain=100.0):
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
        v_ac = math.hypot(*components(v)) / (voltage_gain * tone.cycles)
        bound = phase_current_bound(raw[48:], calibration, code)
        if max(peak_i, peak_v) >= 9.8:
            raise IOError("相位累加窗超出 ADC 有效范围")
        if max(peak_i * scale, i_ac, bound) >= limits.current:
            raise IOError("相位累加窗电流上界达到保护限值")
        if max(peak_v / voltage_gain, v_ac) >= limits.headroom:
            raise IOError("相位累加窗电位超出保护范围")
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


def sample(raw, index, tone, calibration, *, external=False, limits=None, code=4, voltage_gain=100.0):
    from ..decoders.fft_adc import impedance
    from ..decoders.pulse_adc import Packet

    q, i, v, peak_i, peak_v = validate(
        raw, tone, calibration, external=external, limits=limits, code=code, voltage_gain=voltage_gain
    )
    scale = imp_range.manual_sensitivity(code)
    current = tuple(single(-x * scale) for x in components(i))
    voltage = tuple(single(x / voltage_gain) for x in components(v))
    re, im, factor, phase, mag = impedance((0, *current), (0, *voltage), False, tone.frequency, False)
    # FFT indices are one-based in these plans. 0 marks non-FFT measurements.
    aux = (
        tone.frequency,
        CLOCK / tone.ticks,
        tone.divider,
        scale,
        voltage_gain,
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
