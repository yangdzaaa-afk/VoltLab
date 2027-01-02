"""Offline 660E current control, without serial transport.

Slot 38 followed by 40 and 88 is identical with both settings of the dummy
selector. Neither command establishes an isolated output. These plans do
not inherit Internal and cannot be passed to the station's device checks.
"""

import math
from dataclasses import dataclass

from ..decoders.adc import single
from ..decoders.potential_adc import Potential
from ..ocpt import Timing, _clock
from ..requests import packet as _packet
from .common import _finish, _setup

# Profile 0. The 660E code uses a separate 10.1 multiplier on range 1.
RANGES = (3.25e-9, 3.25e-8, 3.25e-7, 3.25e-6, 3.25e-5, 3.25e-4, 3.25e-3, 3.25e-2, 0.325)


def range_setting(amps):
    """Return the decimal range index and nominal control voltage, at 0x753DA0."""
    amps = single(amps)
    for i, cap in enumerate(RANGES):
        if abs(amps) <= cap:
            code = 9 - i
            return code, single(amps * (10.0**code if code != 1 else single(10.1)))
    raise ValueError("电流超出当前 660E 配置可核对的量程")


def dac(volts):
    # 0x70D2D0 truncates after adding 0.1, not after adding 0.5.
    value = int(single(volts) / single(0.0001) + 32768 + single(0.1))
    if not 0 <= value <= 65535:
        raise ValueError("电流换算结果超出输出字范围，不能按回绕值解释")
    return value


def _finite(value):
    return type(value) in (float, int) and math.isfinite(value)


def prepare_us(sample_us, peak):
    # Profile 0, thresholds measured in integer microseconds. At zero
    # bandwidth slot 6 skips code 4, whereas slot 126 still uses it.
    pole = sum(sample_us >= n for n in (30, 300, 3000, 29994, 299932, 2999311, 29993103, 299931016))
    filt = 3 if pole == 4 else min(pole, 7)
    base = _setup(filt, 32768, 0, second_filter=pole)
    return (
        *base[:2],
        (_packet(0, 3), 18),
        *base[3:6],
        (_packet(145, int(abs(peak) > 0.02)), 0),
        (_packet(38), 0),
        *base[8:12],
        *base[13:17],
    )


def finish():
    seq = _finish()
    return (seq[0], (_packet(41), 0), seq[0], (_packet(0, 3), 18), *seq[2:4], *seq[5:])


def timer_words(dt):
    """Check the final hardware timer, after any host count adjustment."""
    words = _clock(dt)
    if any(value is not None and not 0 <= value <= 0xFFFF for value in words):
        raise ValueError("自动调整后超过恒流计时器的 16 位分频范围，请缩短程序或减少循环")
    return words


def sample_mode(dt, *, allow_two=True):
    # +1E48, +1E40, +181C for the 660E at the high-speed link.
    if dt < single(single(0.00199999) / 6):
        if allow_two and dt >= single(single(0.0012499) / 6):
            return 2, 1
        return 1, 1
    divider = single((dt - 3 * single(0.0001)) / single(0.000002))
    if divider <= 255:
        return 3, int(divider)
    return 4, min(65535, int(single((dt - 4 * single(0.0001)) / single(0.000002))))


@dataclass(frozen=True)
class CurrentStep:
    number: int
    ma: float
    ms: float
    count: int
    code: int
    output: int


@dataclass(frozen=True)
class Reading:
    index: int
    time: float
    potential: float
    raw: int
    segment: int
    cycle: int
    stop: str = ""


@dataclass(frozen=True)
class Series:
    points: tuple[Reading, ...]
    trigger: Reading | None
    state: str
    violations: tuple[Reading, ...] = ()


@dataclass(frozen=True)
class MultiCurrent:
    steps: tuple[CurrentStep, ...]
    cycles: int
    shared: bool
    anodic: bool
    low: float
    high: float
    sample_ms: float
    timing: Timing
    setup: tuple
    request: bytes
    finish: tuple
    method = "ISTEP"

    @property
    def count(self):
        return self.timing.count

    def channel(self, coeff):
        return Potential(
            "ISTEP",
            self.timing.mode,
            self.count,
            10.0,
            coeff["zero"],
            coeff["gain"],
            self.timing.interval,
            divider=self.timing.low if self.timing.mode > 2 else 1,
        )

    def schedule(self):
        for cycle in range(1, self.cycles + 1):
            for step in self.steps:
                for _ in range(step.count):
                    yield cycle, step

    def decode(self, raw, coeff):
        """The out-of-window value was received but is not a completed point."""
        spec = self.channel(coeff)
        size = spec.size
        if not isinstance(raw, bytes) or len(raw) % size or len(raw) > size * self.count:
            raise ValueError("ISTEP 存在残帧或多余数据")
        out = []
        violations = []
        for i, (cycle, step) in enumerate(self.schedule()):
            if size * i == len(raw):
                break
            data = raw[size * i : size * (i + 1)]
            v = voltage(spec, data, i + 1)
            reason = "high" if v > self.high else "low" if v < self.low else ""
            value = Reading(
                i + 1,
                single((i + 1) * spec.interval),
                v,
                int.from_bytes(data, "little"),
                step.number,
                cycle,
                reason,
            )
            # 0x754B24 bypasses the host comparison in mode 1. Keep
            # those violations explicit, even when the native trace continues.
            if reason and spec.mode == 1:
                violations.append(value)
            elif reason:
                if (i + 1) * size != len(raw):
                    raise ValueError("ISTEP 越限读数后还有数据，需单独核对")
                return Series(tuple(out), value, "limit")
            out.append(value)
        return Series(
            tuple(out), None, "complete" if len(out) == self.count else "partial", tuple(violations)
        )


def voltage(spec, data, index):
    if int.from_bytes(data, "little") > 65535 * spec.divider:
        raise ValueError(f"第 {index} 个电位读数超出累加器范围")
    return spec.sample(data, index, 0.0).values[0]


def istep(rows, sample_ms, cycles, *, low=-1.0, high=1.0, shared=True, anodic=True):
    """Compile a validated offline plan. Each row is a pair of mA and ms."""
    if type(sample_ms) is not int or not 2 <= sample_ms <= 1000:
        raise ValueError("整数间隔须为 2–1000 ms")
    if not isinstance(rows, (list, tuple)) or any(
        not isinstance(row, (tuple, list))
        or len(row) != 2
        or type(row[1]) is not int
        or row[1] % sample_ms
        for row in rows
    ):
        raise ValueError("请按完整的采样间隔设置")
    p = sequence(
        rows, sample_ms * 1000, cycles, low=low, high=high, shared=shared, anodic=anodic, legacy=True
    )
    if p.timing.interval != single(sample_ms / 1000):
        raise ValueError("该计划会自动延长记录间隔，请核对实际时序")
    return p


# Initial +1348 and +134C from the 21.02 constructor. The reduced
# windows are only for legacy schedules and reduced-buffer replays.
INITIAL_WINDOWS = (256_000, 262_120)
LEGACY_WINDOWS = (4_000, 60_000)


def sequence(rows, sample_us, cycles, *, low=-1.0, high=1.0, shared=True, anodic=True, legacy=False):
    """Rows in mA and ms, interval in integer µs. Allow native adjustment."""
    if type(sample_us) is not int or not 10 <= sample_us <= 1000000:
        raise ValueError("记录间隔应为 10 µs 到 1 s 的整微秒数")
    if (
        not isinstance(rows, (tuple, list))
        or not 1 <= len(rows) <= 12
        or type(cycles) is not int
        or not 1 <= cycles <= 10000
        or type(shared) is not bool
        or type(anodic) is not bool
    ):
        raise ValueError("请核对 1–12 段电流、循环次数与量程设置")
    if (
        not _finite(low)
        or not _finite(high)
        or not -10 <= low < high <= 10
        or single(low) >= single(high)
    ):
        raise ValueError("电位上下限无效")
    if any(not isinstance(row, (list, tuple)) or len(row) != 2 for row in rows):
        raise ValueError("每段应包括电流和时长")
    amps = []
    total = 0.0
    for ma, ms in rows:
        if not _finite(ma) or abs(ma) > 400 or not _finite(ms) or not 0 <= ms <= 100_000_000:
            raise ValueError("电流或时长无效，请按完整的采样间隔设置")
        amps.append(single(ma / 1000))
        total = single(total + single(ms / 1000))
    # The capacity is picked once, before any interval change.
    dt = single(sample_us / 1e6)
    normal, fast = LEGACY_WINDOWS if legacy else INITIAL_WINDOWS
    capacity = fast if dt < single(single(0.00199999) / 6) else normal
    durations = [single(ms / 1000) for _, ms in rows]
    # 7541BA selects host capacity once. At 75424B a second loop
    # separately bounds each step's single-word repetition count.
    longest = max(durations)
    while total / dt * cycles > capacity or longest / dt > 65535:
        dt *= 2
        if legacy and dt > 32:
            raise ValueError("记录间隔自动调整后超过 32 s，需核对计时字段")
    counts = [int(sec / dt + 0.001) if sec >= max(dt, 0.0009999) else 0 for sec in durations]
    n = sum(counts) * cycles
    if not 1 <= n <= capacity:
        raise ValueError("自动调整后没有有效阶跃或点数超出容量")
    mode, divider = sample_mode(dt, allow_two=False)
    shift = 0
    if mode == 1:
        shift = round(dt * 1e6).bit_length() - 2
        divider = 1 << shift
    t = Timing(dt, n, mode, *timer_words(dt), divider, shift)
    # Use the same maximum over all 12 entries as the native shared branch,
    # even for a row whose duration is zero. Never reproduce 0/0 in that path.
    peak = max(amps, key=abs)
    if shared and not peak:
        raise ValueError("共用量程下所有电流为零，原厂缩放会出现零除，请改为分段量程")
    sign = -1 if anodic else 1
    if shared:
        code, level = range_setting(peak)
    steps = []
    words = [0] * 152
    for j, ((ma, ms), a) in enumerate(zip(rows, amps, strict=True)):
        div = counts[j]
        r = output = 0
        if div:
            if shared:
                r = code
                drive = single(level * a / peak)
            else:
                r, drive = range_setting(a)
            output = dac(sign * drive)
            words[48 + j] = r
            words[72 + j] = div
            words[84 + j] = output
            words[96 + j] = 1
            words[122] = r
        steps.append(CurrentStep(j + 1, ma, ms, div, r, output))
    words[114:117] = [37, 32768, 32768]
    words[124:127] = [t.reload, t.prescale, t.factor or 0]
    words[130:138] = [n & 0xFFFF, n >> 16, 1, 1, t.mode, 0, t.low, t.high]
    words[139] = cycles
    setup = prepare_us(sample_us, peak)
    setup = (*setup, *setup[9:11], setup[0], (_packet(40, words[122]), 0))
    return MultiCurrent(
        tuple(steps),
        cycles,
        shared,
        anodic,
        single(low),
        single(high),
        sample_us / 1000,
        t,
        setup,
        _packet(88, *words),
        finish(),
    )
