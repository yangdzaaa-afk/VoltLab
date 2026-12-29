"""Reconstruct CHI 21.02 BE intervals from individual, already-calibrated readings.

The original displayed current and its charge have different reduction rules.
Keep this model outside device control. In particular, a storage boundary is
never a request to stop an instrument.
"""

from dataclasses import dataclass
from math import isfinite

from voltlab.acquisition.decoders.adc import single


@dataclass(frozen=True)
class Clock:
    interval: float
    group: int
    width: int
    divider: int

    @property
    def spacing(self):
        return single(self.interval * self.group)


def clock(interval, *, automatic=True):
    """Read spacing, initial storage grouping, payload width and nominal count."""
    if type(interval) not in (float, int) or not 0.01 <= interval <= 100 or type(automatic) is not bool:
        raise ValueError("电解记录间隔应为 0.01 至 100 s")
    dt = single(interval)
    if dt <= 0.099999:
        step = single(0.01)
        # 0x75A7FA. A short storage interval is mapped to complete 10 ms groups.
        return Clock(step, int(dt / step + single(0.1)), 3, 10)
    width = 4
    ticks = single((dt - (single(0.005) if automatic else width * single(1e-4))) / single(2e-6))
    if ticks > 65536:
        width = 5
        if not automatic:
            ticks = single((dt - width * single(1e-4)) / single(2e-6))
    return Clock(dt, 1, width, min(int(ticks), 1 << 24))


PRE = clock(0.1)


def pre_count(seconds, *, limit=5_000_000):
    """Count conversions through the first elapsed time strictly greater than the setting."""
    if type(seconds) not in (float, int) or not 0 <= seconds <= 1e6:
        raise ValueError("预电解时长无效")
    target = single(seconds)
    if target <= 0.0001:
        return 0
    if type(limit) is not int or limit <= 0 or target >= limit * PRE.interval * 1.25:
        raise ValueError("预电解除以采样间隔后的点数过多，请缩短时长")
    t = 0.0
    for i in range(1, limit + 1):
        t = single(t + PRE.interval)
        if t > target:
            return i
    raise ValueError("预电解点数超过试读上限，请缩短时长")


@dataclass(frozen=True)
class Reading:
    index: int
    elapsed: float
    current: float
    charge: float
    ratio: float | None


def residual(currents, spacing):
    """0x75A12F. Return the stored residual and the number of contributing points."""
    n = len(currents)
    if not n or not isfinite(spacing) or spacing <= 0:
        raise ValueError("请先确认预电解记录和点距")
    duration = n * single(spacing)
    if duration <= 1:
        count, samples = n, currents
    else:
        count = int(1 / single(spacing) + 0.5) if duration <= 100 else n // 100
        if not 1 <= count <= n:
            raise ValueError("预电解末段点数不足")
        samples = reversed(currents[-count:])
    accumulator = 0.0
    for value in samples:
        if not isfinite(value):
            raise ValueError("预电解读数无效")
        accumulator = single(accumulator + single(value))
    return single(accumulator / count), count


class Storage:
    """Keep both the uncompressed interval output and the host's reduced display.

    capacity is the number of current slots. The original reserves an equal
    number of slots for charge. When full it retains every second *old* reading
    and doubles the group size only for *new* readings (0x75ABF3).
    """

    def __init__(self, timing, capacity=2000):
        if type(capacity) is not int or not 4 <= capacity <= 5_000_000 or capacity % 2:
            raise ValueError("电解显示容量应为不小于 4 的偶数")
        if not isinstance(timing, Clock) or timing.group < 1 or timing.interval <= 0:
            raise ValueError("电解采样时序无效")
        self.timing = timing
        self.capacity = capacity
        self.display = []
        self.total = 0
        self.first = self.accumulator = self.storage_sum = self.charge = self.elapsed = 0.0
        self.storage_group = timing.group
        self.ratio = None

    @property
    def spacing(self):
        return single(self.storage_group * self.timing.interval)

    def feed(self, current):
        if not isfinite(current):
            raise ValueError("电解读数无效")
        current = single(current)
        t = self.timing
        self.total += 1
        self.elapsed = single(self.elapsed + t.interval)
        self.charge = single(self.charge + current * t.interval)
        self.accumulator = single(self.accumulator + current)
        self.storage_sum = single(self.storage_sum + current)
        if self.total <= t.group:
            self.first = self.accumulator
        if self.total % t.group:
            return None
        mean = single(self.accumulator / t.group)
        self.accumulator = 0.0
        # 0x75AD10 stores the current mean at binary32 but keeps the first
        # group mean in the FPU until division. A zero baseline has no ratio.
        self.ratio = abs(single(mean / (self.first / t.group) * 100)) if self.first else None
        point = Reading(self.total, self.elapsed, mean, self.charge, self.ratio)
        if self.total % self.storage_group == 0:
            stored = single(self.storage_sum / self.storage_group)
            self.storage_sum = 0.0
            self.display.append(Reading(self.total, self.elapsed, stored, self.charge, self.ratio))
            if len(self.display) == self.capacity:
                self.display = self.display[1::2]
                self.storage_group *= 2
        return point

    def residual(self):
        return residual([p.current for p in self.display], self.spacing)
