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
from ..ocpt_run import _packet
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


def prepare(sample_ms, peak):
    # The first filter is at zero bandwidth. The second has a different
    # threshold, even when the sample clock and the averaging mode match.
    filt = 2 if sample_ms == 2 else 3 if sample_ms < 300 else 5
    pole = 2 if sample_ms == 2 else 3 if sample_ms < 30 else 4 if sample_ms < 300 else 5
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


def timing(sample_ms, count):
    if type(sample_ms) is not int or not 2 <= sample_ms <= 1000:
        raise ValueError("当前离线核对范围为 2–1000 ms 的整数间隔")
    dt = single(sample_ms / 1000)
    return Timing(dt, count, 4, *_clock(dt), min(65535, 500 * sample_ms - 200), 0)


@dataclass(frozen=True)
class CurrentStep:
    number: int
    ma: float
    ms: int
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


@dataclass(frozen=True)
class MultiCurrent:
    steps: tuple[CurrentStep, ...]
    cycles: int
    shared: bool
    anodic: bool
    low: float
    high: float
    sample_ms: int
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
            4,
            self.count,
            10.0,
            coeff["zero"],
            coeff["gain"],
            self.timing.interval,
            divider=self.timing.low,
        )

    def schedule(self):
        for cycle in range(1, self.cycles + 1):
            for step in self.steps:
                for _ in range(step.count):
                    yield cycle, step

    def decode(self, raw, coeff):
        """The out-of-window value was received but is not a completed point."""
        spec = self.channel(coeff)
        if not isinstance(raw, bytes) or len(raw) % 4 or len(raw) > 4 * self.count:
            raise ValueError("ISTEP 存在残帧或多余数据")
        out = []
        for i, (cycle, step) in enumerate(self.schedule()):
            if 4 * i == len(raw):
                break
            data = raw[4 * i : 4 * i + 4]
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
            if reason:
                if (i + 1) * 4 != len(raw):
                    raise ValueError("ISTEP 越限读数后还有数据，需单独核对")
                return Series(tuple(out), value, "limit")
            out.append(value)
        return Series(tuple(out), None, "complete" if len(out) == self.count else "partial")


def voltage(spec, data, index):
    if int.from_bytes(data, "little") > 65535 * spec.divider:
        raise ValueError(f"第 {index} 个电位读数超出累加器范围")
    return spec.sample(data, index, 0.0).values[0]


def istep(rows, sample_ms, cycles, *, low=-1.0, high=1.0, shared=True, anodic=True):
    """Compile a validated offline plan. Each row is a pair of mA and ms."""
    t = timing(sample_ms, 1)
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
        if (
            not _finite(ma)
            or abs(ma) > 400
            or type(ms) is not int
            or not 0 <= ms <= 10000000
            or ms % sample_ms
        ):
            raise ValueError("电流或时长无效，请按完整的采样间隔设置")
        amps.append(single(ma / 1000))
        total = single(total + single(ms / 1000))
    n = sum(ms // sample_ms for ma, ms in rows) * cycles
    if not n or total / t.interval * cycles > 4000:
        raise ValueError("离线对照需要 1–4000 点且不能触发自动延长采样间隔")
    t = timing(sample_ms, n)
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
        div = ms // sample_ms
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
    words[130:137] = [n, 0, 1, 1, 4, 0, t.low]
    words[139] = cycles
    setup = prepare(sample_ms, peak)
    setup = (*setup, *setup[9:11], setup[0], (_packet(40, words[122]), 0))
    return MultiCurrent(
        tuple(steps),
        cycles,
        shared,
        anodic,
        single(low),
        single(high),
        sample_ms,
        t,
        setup,
        _packet(88, *words),
        finish(),
    )
