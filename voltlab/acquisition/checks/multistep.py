"""Fixed-range 660E multi-potential steps with a fully specified schedule.

The 21.02 high-speed STEP path uses slot 82. Each active step supplies one
count, a 0.1 mV DAC code and an enable word. Durations are exact multiples of
the sampling interval, so no implicit skipping or rounding is necessary.
"""

from dataclasses import dataclass

from ..decoders.adc import single
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from .common import RANGE, Internal, _finish, _setup

INTERVALS_MS = (10, 20, 25, 40, 50, 100, 125, 200, 250, 500)
MAX_STEPS = 12
MAX_MV = 10
MAX_CYCLES = 10
MAX_POINTS = 600
MAX_MS = 30000


@dataclass(frozen=True, kw_only=True)
class Program(Internal):
    levels: tuple[int, ...]
    samples: tuple[int, ...]
    cycles: int
    sample_ms: int

    @property
    def pulse(self):
        return True

    def schedule(self):
        """One nominal step and cycle number for each original measurement."""
        for cycle in range(1, self.cycles + 1):
            for step, (mv, n) in enumerate(zip(self.levels, self.samples, strict=True), 1):
                for _ in range(n):
                    yield cycle, step, mv

    def settings(self):
        return dict(
            method="STEP",
            levels=list(self.levels),
            durations_ms=[n * self.sample_ms for n in self.samples],
            sample_ms=self.sample_ms,
            cycles=self.cycles,
        )


def build(levels, durations_ms, sample_ms, cycles):
    if type(sample_ms) is not int or sample_ms not in INTERVALS_MS:
        raise ValueError("请核对 STEP 采样间隔")
    if type(cycles) is not int or not 1 <= cycles <= MAX_CYCLES:
        raise ValueError("STEP 循环次数应为 1 至 10")
    if (
        not isinstance(levels, list)
        or not isinstance(durations_ms, list)
        or len(levels) != len(durations_ms)
        or not 1 <= len(levels) <= MAX_STEPS
    ):
        raise ValueError("STEP 需 1 至 12 段，每段同时填写电位和时长")
    if any(type(m) is not int or abs(m) > MAX_MV for m in levels):
        raise ValueError("STEP 内置电阻检查电位限 ±10 mV 范围内的整数")
    if any(type(t) is not int or not sample_ms <= t <= MAX_MS or t % sample_ms for t in durations_ms):
        raise ValueError("各段时长须为采样间隔的正整数倍，单位 ms")
    counts = tuple(t // sample_ms for t in durations_ms)
    points = sum(counts) * cycles
    if not 2 <= points <= MAX_POINTS or points * sample_ms > MAX_MS:
        raise ValueError("STEP 内置电阻检查需 2 至 600 点，总时长不超过 30 秒")

    dt = single(sample_ms / 1000)
    reload, prescale, factor = _clock(dt)
    divider = min(65535, 500 * sample_ms - 200)
    timing = Timing(dt, points, 4, reload, prescale, factor, divider, 0)
    words = [0] * 152
    # Keep the 72 unused leading words in this version of the request.
    words[72 : 72 + len(counts)] = counts
    words[84:96] = [32768] * 12
    words[84 : 84 + len(levels)] = [32768 + 10 * m for m in levels]
    words[96 : 96 + len(levels)] = [1] * len(levels)
    words[114:117] = [37, 32768, 32768]
    words[122] = RANGE
    words[124:127] = [reload, prescale, factor]
    words[130:137] = [points, 0, 1, 1, 4, 0, divider]
    words[139] = words[143] = cycles
    filt, bandwidth, second = (
        (3, 5, 4) if sample_ms <= 25 else (5, 6, 5) if sample_ms < 500 else (6, 6, 6)
    )
    base = _setup(filt, 32768, bandwidth, second_filter=second)
    setup = (*base[:17], *base[9:11], *base[17:])
    return Program(
        "STEP",
        0,
        sample_ms / 1000,
        points,
        timing,
        setup,
        _packet(82, *words),
        _finish(),
        levels=tuple(levels),
        samples=counts,
        cycles=cycles,
        sample_ms=sample_ms,
    )


def resolve(settings):
    if (
        set(settings) != {"method", "levels", "durations_ms", "cycles", "sample_ms"}
        or settings["method"] != "STEP"
    ):
        raise ValueError("STEP 检查参数不完整或有多余选项")
    return build(settings["levels"], settings["durations_ms"], settings["sample_ms"], settings["cycles"])
