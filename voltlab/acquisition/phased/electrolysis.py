"""Offline bulk electrolysis. Each interval integrates a virtual RC step, before ADC rounding."""

from dataclasses import dataclass, replace
from math import exp, expm1, floor, log10

from voltlab.data.potential_program import intervals

from ..checks.be_history import PRE, Clock, Storage, clock, pre_count, run_windows
from ..decoders.adc import single
from ..decoders.pulse_adc import Pulse

TAU = 2.0
MAX_READS = 5_000_000


@dataclass(frozen=True)
class Stage:
    pre: bool
    timing: Clock
    groups: int
    level: float
    start: float
    delay: float

    @property
    def spec(self):
        t = self.timing
        return Pulse(
            "BE",
            t.width,
            self.groups * t.group,
            10.0,
            0.0,
            1.0,
            9.8,
            t.interval,
            "anodic",
            divider=t.divider,
        )

    @property
    def label(self):
        return "预电解电流" if self.pre else "电解电流"

    def word(self, i):
        t = self.timing
        # A 1 MOhm shunt with a series 1 kOhm, 2 mF branch. The capacitor
        # starts the second stage at the state reached during pre-electrolysis.
        a = t.interval / TAU
        factor = exp(-a * i) * (-expm1(-a)) / a
        amps = self.level / 1e6 + (self.level - self.start) * factor / 1000
        code = max(0, min(12, floor(log10(8 / abs(amps))))) if amps else 12
        adc = amps / single(10.0**-code)
        count = round(32768 * (1 + adc / 10.0) * t.divider)
        return bytes((code,)) + count.to_bytes(t.width, "little")

    def records(self):
        spec = self.spec
        for i in range(spec.length):
            yield self.word(i)

    def endpoint(self, ratio):
        """Find the same first strict crossing as the receiver. Do not forecast a sample."""
        if not ratio:
            return self.groups
        spec = self.spec
        store = Storage(self.timing)
        threshold = single(ratio)
        for i, raw in enumerate(self.records()):
            p = spec.sample(raw, i + 1, store.charge)
            group = store.feed(p.values[0])
            if group is None:
                continue
            if group.ratio is None:
                return self.groups
            if group.ratio < threshold:
                return (i + 1) // self.timing.group
            # Once the exponential is exactly zero, all subsequent ADC
            # groups are bit-identical. Test one complete constant group.
            if exp(-(i + 1 - self.timing.group) * (self.timing.interval / TAU)) == 0:
                break
        return self.groups


def program(*, interval, duration, level, pre_level, pre_time, ratio, run_time=None):
    timing = clock(interval)
    step = timing.group / 100 if timing.width == 3 else interval
    n = intervals(duration, step)
    if run_time is not None:
        n = run_windows(timing, run_time, limit=min(n * timing.group, MAX_READS)) or n
    if n < 2:
        raise ValueError("请延长预览时段，正式电解试读至少需要两个完整记录间隔")
    if n * timing.group > MAX_READS:
        raise ValueError("电解试读最多读取 5,000,000 个原始值，请缩短预览时段或加大间隔")
    before = pre_count(pre_time, limit=MAX_READS - n * timing.group)
    if not 0 <= ratio <= 100:
        raise ValueError("终止电流比应为 0 至 100%")
    if not all(abs(v) <= 10 + 1e-9 for v in (level, pre_level)):
        raise ValueError("请核对参比标度下的电解电位")
    elapsed = single(before * PRE.interval)
    start = pre_level * (-expm1(-before * PRE.interval / TAU))
    main = Stage(False, timing, n, level, start, elapsed)
    groups = main.endpoint(ratio)
    if groups < 2:
        raise ValueError("首组已触发终止电流比，无法形成曲线，请调低比值后再试读")
    stages = [replace(main, groups=groups)]
    if before:
        stages.insert(0, Stage(True, PRE, before, pre_level, 0.0, 0.0))
    return tuple(stages), n
