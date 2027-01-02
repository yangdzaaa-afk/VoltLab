"""Profile 0, slot 81. Keep each SSF timer, range and frame boundary distinct."""

from bisect import bisect_right
from dataclasses import dataclass
from functools import cached_property
from itertools import accumulate

from ..decoders.adc import single
from ..decoders.charge_adc import SweepStep
from ..ocpt import Timing, _clock
from ..requests import packet
from .common import Program, _finish, step_input
from .native_adc import level


@dataclass(frozen=True)
class Segment:
    number: int
    mode: int
    count: int
    reads: int
    divisor: int
    interval: float
    start: float
    delta: float
    programmed: float

    @property
    def sweep(self):
        return bool(self.number % 2)


@dataclass(frozen=True)
class Input:
    method: str
    length: int
    interval: float
    mode: int
    full_scale: float
    adc_zero: float
    adc_gain: float
    sensitivity: float
    frames: tuple[SweepStep, ...]
    overflow_at: float = single(9.8)

    @property
    def aux_zero(self):
        return self.frames[0].second_zero

    @property
    def aux_gain(self):
        return self.frames[0].second_gain

    @cached_property
    def endpoints(self):
        return tuple(accumulate(f.length for f in self.frames))

    def at(self, index):
        if not 0 <= index < self.length:
            raise ValueError("SSF 读取点号越界")
        i = bisect_right(self.endpoints, index)
        return self.frames[i], index - (self.endpoints[i - 1] if i else 0)

    @property
    def size(self):
        return max(f.size for f in self.frames)

    @property
    def divider(self):
        return [f.divider for f in self.frames]


@dataclass(frozen=True, kw_only=True)
class Scan(Program):
    parts: tuple[Segment, ...]
    code: int
    initial: float

    @property
    def auxiliary(self):
        # Slot 81 mode 14 is a fixed-range pair, not a CV range tag.
        return self.timing.mode == 14

    @property
    def conversions(self):
        return (1 + self.auxiliary) * sum(p.count * p.reads for p in self.parts)

    @property
    def deferred(self):
        return [p.number for p in self.parts if p.mode == 1]

    def channel(self, coeff, *, auxiliary=None):
        if self.deferred:
            raise ValueError("SSF 高速段在采集结束后集中回读，尚未核对实时保护")
        return self.decoder(coeff, auxiliary=auxiliary)

    def decoder(self, coeff, *, auxiliary=None):
        """Frame layouts in program order. Mode 1 is read back last, with reversed polarity."""
        if coeff["span"] != 10 or coeff["channel"] != 1:
            raise ValueError("SSF 需要第一通道的 10 V 满标度标定")
        if self.auxiliary != (auxiliary is not None):
            raise ValueError("SSF 第二通道标定与采集方式不符")
        second = {}
        if self.auxiliary:
            if auxiliary["channel"] != 2 or auxiliary["span"] != 10:
                raise ValueError("SSF 同步电压需第二通道的 10 V 满标度标定")
            second = dict(second_scale=10.0, second_zero=auxiliary["zero"], second_gain=auxiliary["gain"])
        sensitivity = single(10.0**-self.code)
        frames = tuple(
            SweepStep(
                "SSF",
                4 if self.auxiliary else part.mode,
                part.count,
                10.0,
                coeff["zero"],
                coeff["gain"],
                single(part.interval),
                single(9.8),
                sensitivity,
                "cathodic" if part.mode == 1 else "anodic",
                "sweep" if part.sweep else "hold",
                part.divisor,
                part.reads,
                **second,
            )
            for part in self.parts
        )
        return Input(
            "SSF",
            self.timing.count,
            self.timing.interval,
            4 if self.auxiliary else self.timing.mode,
            10.0,
            coeff["zero"],
            coeff["gain"],
            sensitivity,
            frames,
        )


def validate_auxiliary(pairs, dt):
    # 21.02, SSF dialog 343/1062, rate entered in mV/s.
    if dt < 0.005 or any(a != b and rate > 200 for a, b, rate, _, _ in pairs):
        raise ValueError("SSF 同步辅助电压要求扫速不超过 200 mV/s，阶跃采样间隔至少 5 ms")


def _sweep(rate, auxiliary=False):
    speed = single(rate / 1000)
    clock = _clock(single(single(0.0001) / speed))
    if auxiliary:
        # 0x74CA89 stores remaining aperture in single precision before
        # ticking. Every pair averages ten times the encoded field.
        aperture = single(single(0.001) / speed - 6 * single(0.0001))
        div = single(aperture / single(0.000002))
        return clock, 14, int(min(div, 65536) / 10 + single(0.001))
    if speed > single(3.0006):
        power = 1 + sum(speed <= edge for edge in (3.125, 6.25, 12.5, 25.1))
        return clock, 1, power
    if speed > 0.2001:
        return clock, 2, 6
    div = single(single(single(0.001) / speed) / single(0.000002))
    return clock, 4, int(min(div, 65536) / 10 + single(0.001))


def _hold(dt, auxiliary=False):
    tick = single(0.000002)
    interval = single(dt)
    clock = _clock(interval)
    if auxiliary:
        # 0x74CDCD halves the time available after the settling interval.
        div = single((interval - 6 * single(0.0001)) / 2 / tick)
        return clock, 14, min(65535, int(div))
    if interval < single(0.00199999) / 6:
        width = single(interval / tick + single(0.0001))
        return clock, 1, 1 << (int(width).bit_length() - 1)
    n = single((interval - 3 * single(0.0001)) / tick)
    if n <= 255:
        return clock, 3, int(n)
    return clock, 4, min(65535, int(single((interval - 4 * single(0.0001)) / tick)))


def _filters(rate, increment, code, dac):
    # First binary32 rates selecting the next 21.02 input filter.
    k = sum(rate >= edge for edge in (0.05011526867747307, 0.5011528134346008, 5.011528015136719))
    secondary = min(5 if increment >= 30 else 4 if increment > 2 else 3, 6 - k)
    band = min(10 if increment >= 30 else 9 if increment > 2 else 8, 10 - k)
    base = step_input(3 if secondary == 4 else secondary, dac, band, secondary, code)
    return (*base[:17], *base[9:11], *base[17:])


def encode(start, pairs, dt, increment, code, *, auxiliary=False):
    """All voltages in V, rate and step in mV/s and mV, time in seconds."""
    if (
        type(increment) is not int
        or not 1 <= increment <= 50
        or not 0.0001 <= dt <= 1
        or not 1 <= len(pairs) <= 6
    ):
        raise ValueError("SSF 需要 1–6 组、1–50 整 mV 扫描增量和有效阶跃间隔")
    if type(auxiliary) is not bool:
        raise ValueError("请核对 SSF 辅助输入")
    if auxiliary:
        validate_auxiliary(pairs, dt)
    bias = level(start * 1000, code)
    words = [0] * 152
    words[84:96] = [32768] * 12
    words[108:114] = [1] * 6
    words[114:117] = [37, bias, 32768]
    words[122:124] = [min(9, code), int(code == 12)]
    words[130] = words[132] = words[133] = 1
    words[139] = 2
    words[140] = int(start < 0)
    words[150] = int(auxiliary)
    parts = []
    timers = []
    fastest = single(0.02) if len(pairs) < 6 else 0.0

    def enable(slot, count, cycles, mode, field, clock):
        if not 1 <= count <= 65535:
            raise ValueError(f"SSF 第 {slot + 1} 段原始读数超出 16 位计数")
        timers.append((slot, mode, clock, field))
        words[48 + slot] = mode
        words[60 + slot] = field
        words[72 + slot] = count
        words[96 + slot] = 1
        parts.append(cycles)

    for j, (begin, end, rate, hold, duration) in enumerate(pairs):
        slot = j * 2
        a, b = level(begin * 1000, code), level(hold * 1000, code)
        level(end * 1000, code)
        words[84 + slot : 86 + slot] = [a, b]
        words[108 + j] = int(end >= begin)
        if not 0 <= rate <= 50000 or not 0 <= duration <= 10000:
            raise ValueError(f"SSF 第 {j + 1} 组扫速或时长不在范围内")
        fastest = max(fastest, single(rate / 1000))
        if begin != end:
            if not 0.1 <= rate or abs(single(single(end) - single(begin))) < 0.01:
                raise ValueError(f"SSF 第 {slot + 1} 段扫速无效或原厂单精度跨度不足 10 mV")
            span = abs(end - begin) * 1000
            n = round(span)
            if abs(span - n) > 1e-7 or n % increment:
                raise ValueError(f"SSF 第 {slot + 1} 段电位跨度需为扫描增量的整倍数")
            clock, mode, field = _sweep(rate, auxiliary)
            words[132] = increment
            words[135] = 10
            dx = increment / 1000 * (1 if end > begin else -1)
            programmed = (a - 32768) / 10000
            if not 0 <= a + (10 * n if dx > 0 else -10 * n) <= 65535:
                raise ValueError("SSF 扫描电位超出单字 DAC 范围")
            part = Segment(
                slot + 1,
                mode,
                n // increment,
                increment if mode != 1 else 1,
                field * 10 if mode in (4, 14) else 1,
                increment / rate,
                single(begin),
                dx,
                programmed,
            )
            enable(slot, n, part, mode, field, clock)
        if duration:
            n = round(duration / dt)
            if abs(duration / dt - n) > 1e-7 or n < 3:
                raise ValueError(f"SSF 第 {slot + 2} 段需要至少 3 个完整阶跃间隔，跳过请填 0")
            t = single(dt)
            if single(duration) < max(0.0009999, 3 * t) or int(single(duration) / t + 0.001) != n:
                raise ValueError(f"原厂单精度会跳过 SSF 第 {slot + 2} 段或改变点数，请调整时长")
            clock, mode, field = _hold(dt, auxiliary)
            part = Segment(
                slot + 2,
                mode,
                n,
                1,
                field if mode >= 3 else 1,
                dt,
                single(hold),
                0.0,
                (b - 32768) / 10000,
            )
            enable(slot + 1, n, part, mode, field, clock)

    count = sum(s.count for s in parts)
    if not 2 <= count <= 256000:
        raise ValueError("SSF 总点数超出未合并记录范围")
    factor = 0
    # The native program builds all sweep clocks, then all step clocks.
    # A short clock retains the last nonzero factor in its unused word.
    for slot, mode, (reload, pre, multiplier), field in sorted(timers, key=lambda t: t[0] % 2):
        factor = multiplier or factor
        words[slot * 4 : slot * 4 + 3] = words[124:127] = [reload, pre, factor]
        words[134] = mode
        words[136] = field
        if slot % 2 and mode == 1:
            words[137] = field.bit_length() - 1
    timing = Timing(
        single(max(p.interval for p in parts)), count, words[134], *words[124:127], words[136], words[137]
    )
    return Scan(
        timing,
        _filters(fastest, increment, code, bias),
        packet(81, *words),
        _finish(),
        parts=tuple(parts),
        code=code,
        initial=(bias - 32768) / 10000,
    )
