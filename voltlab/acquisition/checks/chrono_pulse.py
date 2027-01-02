"""CHI660E 21.02 phased current programs, slots 69–71. No relay target or port."""

from dataclasses import dataclass
from math import isfinite
from struct import pack, unpack

from ..decoders import pulse_clock
from ..decoders.adc import single
from ..ocpt import Timing, _clock
from ..requests import packet
from . import dac, native_adc
from .common import _finish

MIN_CONDITIONING = single(0.001)
SLOTS = {"DPA": 69, "DDPA": 70, "TPA": 71}


@dataclass(frozen=True)
class Phases:
    method: str
    initial: float
    levels: tuple
    seconds: tuple
    count: int
    step: float
    stop: float
    monitored: bool
    open1: bool = False
    open2: bool = False

    @property
    def sampled(self):
        return pulse_clock.MEASURED[self.method]

    @property
    def divisors(self):
        return pulse_clock.divisors(self.method, self.seconds)

    @property
    def period(self):
        return pulse_clock.period(self.seconds)

    def validate(self):
        if (
            self.method not in SLOTS
            or type(self.open1) is not bool
            or type(self.open2) is not bool
            or (self.open2 and self.method != "DDPA")
            or len(self.levels) != (6 if self.method == "DDPA" else 3)
            or len(self.seconds) != len(self.levels)
            or not 2 <= self.count <= 100000
            or not isfinite(self.initial)
            or abs(self.initial) > 10
            or any(not isfinite(x) or abs(x) > 3.2767 for x in self.levels)
        ):
            raise ValueError("计时脉冲段数、电位或周期数超出已核对的编码范围")
        if not self.step:
            return
        start = self.levels[-1]
        if (
            self.method != "TPA"
            or abs(self.stop) > 3.2767
            or pulse_clock.third_count(start, self.stop, abs(self.step)) != self.count
        ):
            raise ValueError("第三脉冲步进电位或点数不符")
        end = pulse_clock.native_end(start, self.stop, self.step, self.period)
        stamps = pulse_clock.native_axis(0.0, self.period, self.count + 1)
        ticks = sum(1 for x in stamps if x <= end)
        if ticks != self.count:
            raise ValueError("第三脉冲按原厂计时时钟将提前结束或越过终点，请使用整步扫描跨度")


def encode(p, code, ratio):
    p.validate()
    sampled = dict(zip(p.sampled, p.divisors, strict=True))
    n = len(p.levels)
    times = tuple(map(single, p.seconds))
    shortest = min(times[j] for j in ((1, 2, 4, 5) if n == 6 else (1, 2)) if times[j] >= MIN_CONDITIONING)
    # First positive binary32 duration selecting the next hardware
    # filter, measured on both sides in 21.02. Decimal 4.5 s is late.
    # DPA and DDPA cleaning durations do not select a filter.
    thresholds = (
        (0x3CF5B418, 0x3E99908F, 0x403FF4B3, 0x41EFF1E0)
        if n == 6
        else (0x3D384713, 0x3EE658D7, 0x408FF787)
    )
    word = unpack("<I", pack("<f", shortest))[0]
    corner = sum(word >= level for level in thresholds)
    first, band, second = ((3, 9, 4), (5, 10, 5), (6, 11, 6), (7, 12, 7), (7, 13, 8))[corner]
    # TPA phase 2 can select a faster filter even though only phase 3
    # is sampled. First binary32 values on the slower side in 21.02.
    if word < 0x3B936C0C:
        first, band, second = 3, 8, 3
    fast = (code == 7 and word < 0x3A831272) or (code == 8 and word < 0x3C23D70D)
    relay = code - 1 if fast else code
    setup = list(native_adc.step_input(first, 32768, band, second, relay))
    if fast:
        setup[3] = (packet(8, 0, 0, 1), 5)
    # The disconnected startup check uses the calibrated high DAC word.
    # At connection, the first active phase replaces it unless there is a hold.
    setup[10] = (packet(4, dac.bias(p.initial, ratio)[0]), 2)
    initial = p.initial if p.monitored else next(v for v, t in zip(p.levels, times, strict=True) if t > 0)
    start = native_adc.level(initial * 1000, code)
    setup[17:17] = [(packet(3, start), 2), (packet(4, 32768), 2)]
    words = [0] * 56
    # The flags belong to the running waveform. They change neither the
    # connection bias above nor the number of conversions per cycle.
    words[6:8] = [int(p.open1), int(p.open2)]
    factor = 0
    for j, (v, t) in enumerate(zip(p.levels, times, strict=True)):
        words[j] = native_adc.level(v * 1000, code)
        active = j in sampled
        ticks = _clock(single(t / 3) if active else t) if t else (0, 0, None)
        # 21.02 leaves the last prescale factor in the ignored timer word.
        factor = ticks[2] or factor
        addr = 9 + 4 * j
        words[addr : addr + 3] = [ticks[0] & 65535, ticks[1], factor]
        # A sub-ms conditioning phase keeps its timer, connection bias and
        # nominal axis duration, but 21.02 writes a zero repeat count.
        div = sampled.get(j, int(t >= MIN_CONDITIONING))
        words[33 + 2 * j : 35 + 2 * j] = [div & 65535, div >> 16]
    if p.step:
        words[3:5] = dac.delta(p.step)
    t = Timing(p.period, p.count, 0, words[9], words[10], words[11], 1, 0)
    return native_adc.Program(t, tuple(setup), packet(SLOTS[p.method], *words), _finish(), len(sampled))


def startup(native, ratio):
    high = int.from_bytes(native.setup[10][0][4:6], "little")
    return (high - 32768) * 10 * dac.scale(ratio) / 32767


def connected(native):
    return (int.from_bytes(native.setup[17][0][4:6], "little") - 32768) / 10000
