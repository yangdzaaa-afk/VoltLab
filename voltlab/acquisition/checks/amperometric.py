"""Verified zero-start, fixed-potential sequences for the internal resistor.

Each ADC integral occupies five bytes. The device produces cycles until the
host stops it. No potential ramp or second electrode is requested.
"""

from dataclasses import dataclass

from ..decoders.adc import single
from ..decoders.pulse_clock import MEASURED
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from .common import Internal, _finish, _setup

SLOTS = {"DPA": 69, "DDPA": 70, "TPA": 71}
WIDTHS = (5, 10)
HOLD_MS = (50, 100, 200)
REPEATS = (5, 10, 20)


@dataclass(frozen=True)
class Program(Internal):
    def settings(self):
        return dict(
            method=self.method, width=self.width, phase_ms=self.hold_ms, cycles=self.count, up=self.up
        )


def resolve(settings):
    if set(settings) == {"method", "levels_mv", "times_ms", "cycles"}:
        plan = sequence(settings)
        if plan.width > max(WIDTHS):
            raise ValueError("当前计时脉冲电阻夹具要求各阶段均在 ±10 mV 内")
        return plan
    if set(settings) != {"method", "width", "phase_ms", "cycles", "up"}:
        raise ValueError("计时脉冲内阻检查参数不完整或有多余选项")
    return cycle_check(**settings)


def levels(method, width, up):
    first = width if up else -width
    return (0, first, -first) + ((0, -first, first) if method == "DDPA" else ())


def cycle_check(method, width, phase_ms, cycles, up):
    if (
        type(method) is not str
        or method not in MEASURED
        or type(width) is not int
        or width not in WIDTHS
        or type(phase_ms) is not int
        or phase_ms not in HOLD_MS
        or type(cycles) is not int
        or cycles not in REPEATS
        or type(up) is not bool
    ):
        raise ValueError("请核对内置电阻计时脉冲的幅度、每步时长、循环次数与方向")
    values = levels(method, width, up)
    duration = single(phase_ms / 1000)
    period = phase_ms * len(values)
    plain = _clock(duration)
    measured = _clock(single(duration / 3))
    divider = phase_ms * 500 // 3
    args = [0] * 56
    for j, mv in enumerate(values):
        capture = j in MEASURED[method]
        args[j] = 32768 + 10 * mv
        pos = 9 + j * 4
        args[pos : pos + 3] = measured if capture else plain
        args[33 + 2 * j] = divider if capture else 1
    setup = _setup(5, 32768, 6)
    return Program(
        method,
        0,
        period / 1000,
        cycles,
        Timing(single(period / 1000), cycles, 0, *plain, 1, 0),
        (*setup[:17], *setup[9:11], *setup[17:]),
        _packet(SLOTS[method], *args),
        _finish(),
        width=width,
        up=up,
        hold_ms=phase_ms,
        period_ms=period,
        divisors=(divider,) * len(MEASURED[method]),
    )


def coordinates(plan):
    elapsed = 0.0
    for _ in range(plan.count):
        # The host stores float32 time after every addition.
        elapsed = single(elapsed + plan.timing.interval)
        yield elapsed


@dataclass(frozen=True)
class Sequence(Program):
    levels_mv: tuple = ()
    times_ms: tuple = ()

    def settings(self):
        return dict(
            method=self.method,
            levels_mv=list(self.levels_mv),
            times_ms=list(self.times_ms),
            cycles=self.count,
        )

    def metadata(self):
        return {
            "电位序列 / mV": list(self.levels_mv),
            "每步时长 / ms": list(self.times_ms),
            "周期 / ms": self.period_ms,
            "各分量累积除数": list(self.divisors),
        }


def sequence(cfg):
    """Fixed levels, independent per-phase times. No wiring or load assumptions."""
    from ..decoders import pulse_clock

    if (
        set(cfg) != {"method", "levels_mv", "times_ms", "cycles"}
        or type(cfg["method"]) is not str
        or cfg["method"] not in SLOTS
    ):
        raise ValueError("计时脉冲字段不符")
    method = cfg["method"]
    n = 6 if method == "DDPA" else 3
    levels_mv, times_ms, cycles = cfg["levels_mv"], cfg["times_ms"], cfg["cycles"]
    if any(
        type(v) is not list or len(v) != n or any(type(i) is not int for i in v)
        for v in (levels_mv, times_ms)
    ):
        raise ValueError("请逐段给出整 mV 电位和整 ms 时长")
    width = max(map(abs, levels_mv))
    if (
        type(cycles) is not int
        or not 2 <= cycles <= 4000
        or width > 3276
        or levels_mv[0]
        or n == 6
        and levels_mv[3]
        or not all(25 <= t <= 1000 for t in times_ms)
    ):
        raise ValueError("固定计时脉冲要求首段及清洗电位为零、各段 25–1000 ms、2–4000 周期且电位能编码")
    times = [t / 1000 for t in times_ms]
    divisors = pulse_clock.divisors(method, times)
    active = dict(zip(MEASURED[method], divisors, strict=True))
    # TPA uses stages 2 and 3 for the filter, but samples only the third.
    shortest = min(times_ms[i] for i in ((1, 2, 4, 5) if n == 6 else (1, 2)))
    boundary = 30 if n == 6 else 45
    k, band, second = (
        (3, 5, 4) if shortest < boundary else (5, 6, 5) if shortest < 10 * boundary else (6, 6, 6)
    )
    setup = _setup(k, 32768, band, second_filter=second)
    words = [0] * 56
    for j, mv in enumerate(levels_mv):
        words[j] = 32768 + 10 * mv
        duration = single(times[j])
        ticks = _clock(single(duration / 3) if j in active else duration)
        pos = 9 + 4 * j
        words[pos : pos + 3] = ticks
        div = active.get(j, 1)
        words[33 + 2 * j : 35 + 2 * j] = [div & 65535, div >> 16]
    return Sequence(
        method,
        0,
        sum(times_ms) / 1000,
        cycles,
        Timing(pulse_clock.period(times), cycles, 0, *_clock(single(times[0])), 1, 0),
        (*setup[:17], *setup[9:11], *setup[17:]),
        _packet(SLOTS[method], *words),
        _finish(),
        width=width,
        up=levels_mv[1] > 0,
        period_ms=sum(times_ms),
        divisors=divisors,
        levels_mv=tuple(levels_mv),
        times_ms=tuple(times_ms),
    )
