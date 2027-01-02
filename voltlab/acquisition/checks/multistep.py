"""Fixed-range 660E multi-potential steps with a fully specified schedule.

The 21.02 high-speed STEP path uses slot 82. Each active step supplies one
count, a 0.1 mV DAC code and an enable word. Durations are exact multiples of
the sampling interval, so no implicit skipping or rounding is necessary.
"""

from dataclasses import dataclass
from fractions import Fraction

from ..decoders.adc import single
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from . import native_adc, step_levels
from .common import RANGE, Internal, _finish, _setup
from .native_adc import _range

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
    variable: bool = False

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
            **({"start_mv": self.mv} if self.variable else {}),
        )


def build(levels, durations_ms, sample_ms, cycles):
    """Original diagnostic choices, including the CLI and existing VLTs."""
    if type(sample_ms) is not int or sample_ms not in INTERVALS_MS:
        raise ValueError("请核对 STEP 采样间隔")
    if type(cycles) is not int or not 1 <= cycles <= MAX_CYCLES:
        raise ValueError("STEP 循环次数应为 1 至 10")
    p = _compile(levels, durations_ms, sample_ms, cycles, 0, False)
    if not legacy(p):
        raise ValueError("STEP 内阻快捷检查限 ±10 mV、600 点和 30 秒")
    return p


def legacy(p):
    return (
        p.mv == 0
        and p.sample_ms in INTERVALS_MS
        and p.cycles <= MAX_CYCLES
        and all(abs(v) <= MAX_MV for v in p.levels)
        and p.count <= MAX_POINTS
        and p.count * p.sample_ms <= MAX_MS
    )


def _compile(
    levels,
    durations_ms,
    sample_ms,
    cycles,
    start_mv,
    variable,
    *,
    code=None,
    ratio=1.0,
    whole_windows=False,
):
    units = (int,) if code is None else (int, Fraction)
    if (
        type(sample_ms) not in units
        or sample_ms * 1000 % 1
        or not (334 if code is not None else 1000) <= sample_ms * 1000 <= 1_000_000
    ):
        raise ValueError("STEP 实时采样间隔为 334 µs 至 1 s")
    us = int(sample_ms * 1000)
    if type(cycles) is not int or not 1 <= cycles <= 10000:
        raise ValueError("STEP 需要 1 至 10000 次循环")
    if (
        not isinstance(levels, list)
        or not isinstance(durations_ms, list)
        or len(levels) != len(durations_ms)
        or not 1 <= len(levels) <= MAX_STEPS
    ):
        raise ValueError("STEP 需 1 至 12 段，每段同时填写电位和时长")
    if code is None:
        dac = _range(start_mv, RANGE)[0]
        codes = [_range(m, RANGE)[0] for m in levels]
    else:
        physical = step_levels.encode(start_mv, levels, ratio, multi=True)
        dac, codes = physical.first, physical.values[: len(levels)]
    if any(
        type(t) not in units
        or not max(1, sample_ms) <= t <= 10000000
        or (t % sample_ms and not (code is not None and whole_windows))
        for t in durations_ms
    ):
        raise ValueError(
            "各段时长至少 1 ms 且不短于采样间隔，请使用间隔的正整数倍或选择按原厂取完整采样窗"
        )
    dt = single(sample_ms / 1000)
    counts = tuple(t // sample_ms for t in durations_ms)
    # 0x74d40b..0x74d442 truncates the ratio after binary32 conversion.
    if any(
        n > 65535 or int(single(t / 1000) / dt + 0.001) != n
        for t, n in zip(durations_ms, counts, strict=True)
    ):
        raise ValueError("STEP 段点数超过单字或原机计时会改变点数，请调整采样间隔")
    points = sum(counts) * cycles
    if not 2 <= points <= 256000:
        raise ValueError("STEP 计划需 2 至 256000 点")
    reload, prescale, factor = _clock(dt)
    # Unlike CA, STEP retains a single 16-bit divisor at long periods.
    width = 3 if us <= 810 else 4
    divider = min(65535, int(single((dt - width * single(0.0001)) / single(2e-6))))
    timing = Timing(dt, points, width, reload, prescale, factor, divider, 0)
    words = [0] * 152
    # Keep the 72 unused leading words in this version of the request.
    words[72 : 72 + len(counts)] = counts
    words[84:96] = [32768] * 12
    words[84 : 84 + len(levels)] = codes
    words[96 : 96 + len(levels)] = [1] * len(levels)
    words[114:117] = [37, dac, 32768]
    words[122] = RANGE
    words[124:127] = [reload, prescale, factor or 0]
    words[130:137] = [points & 65535, points >> 16, 1, 1, width, 0, divider]
    words[139] = words[143] = cycles
    filt, bandwidth, second = (
        (3, 4, 3)
        if sample_ms < 3
        else (3, 5, 4)
        if us < 29994
        else (5, 6, 5)
        if us < 299932
        else (6, 6, 6)
    )
    if code is not None:
        words[122:124] = [min(code, 9), int(code == 12)]
        # Native 82 uses the sign of the unquantized initial voltage, even
        # when its DAC word is identical to the one for zero volts.
        words[140] = int(single(start_mv / 1000) < 0)
        adjust = 8 + sum(us >= edge for edge in (3000, 29994, 299932))
        base = native_adc.step_input(filt, dac, adjust, second, code)
        words[84:96] = physical.values
        words[116:118] = physical.high, physical.low
        setup = physical.settings(base)
        return native_adc.Program(timing, setup, _packet(82, *words), _finish())
    base = _setup(filt, dac, bandwidth, second_filter=second)
    setup = (*base[:17], *base[9:11], *base[17:])
    return Program(
        "STEP",
        start_mv,
        sample_ms / 1000,
        points,
        timing,
        setup,
        _packet(82, *words),
        _finish(),
        variable=variable,
        levels=tuple(levels),
        samples=counts,
        cycles=cycles,
        sample_ms=sample_ms,
    )


FIELDS = {"method", "levels", "durations_ms", "cycles", "sample_ms"}


def compile_plan(settings, *, code=None, ratio=1.0, whole_windows=False):
    if set(settings) != FIELDS | {"start_mv"} or settings["method"] != "STEP":
        raise ValueError("STEP 计划不完整或有多余选项")
    return _compile(
        settings["levels"],
        settings["durations_ms"],
        settings["sample_ms"],
        settings["cycles"],
        settings["start_mv"],
        True,
        code=code,
        ratio=ratio,
        whole_windows=whole_windows,
    )


def resolve(settings, *, external=False):
    if set(settings) == FIELDS and settings["method"] == "STEP":
        return build(
            settings["levels"], settings["durations_ms"], settings["sample_ms"], settings["cycles"]
        )
    p = compile_plan(settings)
    if p.mv and not external:
        raise ValueError("内阻响应核对需要 STEP 起始电位为零，外接 WE1 单独审核")
    if any(abs(m) > MAX_MV for m in (p.mv, *p.levels)):
        raise ValueError("现用 STEP 夹具限 ±10 mV")
    if p.count > 4000 or p.count * p.sample_ms >= 3600000:
        raise ValueError("当前 STEP 采集缓存限 4000 点，采集时长须短于一小时")
    return p
