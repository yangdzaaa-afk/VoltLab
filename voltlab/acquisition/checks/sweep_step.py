"""Six independently skippable sweep/hold pairs on the 660E dummy route.

The hardware takes one 32-bit sum per mV. A sweep plot point averages
one or more of these sums, whereas each hold point consumes just one.
No external cell selection, delay, repeat, or interpreter for request bytes.
"""

from dataclasses import dataclass
from functools import cached_property

from ..decoders.adc import single, word
from ..decoders.charge_adc import SweepStep, volts
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from .common import RANGE, SENSITIVITY, Internal, _finish, _setup
from .multistep import INTERVALS_MS, MAX_MS, MAX_MV, MAX_POINTS

RATES = (10, 20, 25, 40, 50, 100, 125, 200)
INCREMENTS = (1, 2, 3, 4, 5, 6, 7, 8, 9, 10)
MAX_PAIRS = 6


@dataclass(frozen=True)
class Position:
    segment: int
    step: int
    elapsed_ms: int
    native_x: float
    mv: int
    interval_ms: int
    divider: int
    reads: int

    @property
    def sweep(self):
        return bool(self.segment % 2)


@dataclass(frozen=True, kw_only=True)
class Program(Internal):
    pairs: tuple
    sample_ms: int
    increment: int
    positions: tuple[Position, ...]
    variable: bool = False

    @property
    def duration(self):
        return self.positions[-1].elapsed_ms / 1000

    def settings(self):
        return dict(
            method="SSF",
            **({"start_mv": self.mv} if self.variable else {}),
            pairs=[list(row) for row in self.pairs],
            sample_ms=self.sample_ms,
            increment=self.increment,
        )

    def channel(self, coeff):
        # Send only compact segment descriptors to the other end. Both
        # computers independently build the schedule from the user's values.
        parts = []
        for p in self.positions:
            if p.step == 1:
                parts.append([p.segment, 0, p.reads, p.divider, p.interval_ms])
            parts[-1][1] += 1
        return Input(
            self.method,
            self.count,
            self.timing.interval,
            4,
            10.0,
            coeff["zero"],
            coeff["gain"],
            self.sensitivity,
            tuple(map(tuple, parts)),
        )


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
    parts: tuple

    def __post_init__(self):
        if (
            self.method != "SSF"
            or type(self.length) is not int
            or not 1 <= self.length <= 4000
            or self.mode != 4
            or self.full_scale != 10.0
            or self.sensitivity != SENSITIVITY
            or not isinstance(self.parts, (list, tuple))
            or not 1 <= len(self.parts) <= 12
        ):
            raise ValueError("SSF 采样参数有误")
        parts = tuple(tuple(p) for p in self.parts)
        total = last = longest = 0
        for part in parts:
            if len(part) != 5 or not all(type(v) is int for v in part):
                raise ValueError("SSF 分段参数有误")
            segment, count, reads, div, ms = part
            if not (
                last < segment <= 12
                and 1 <= count <= 4000
                and 1 <= reads <= 50
                and 1 <= div <= 65535
                and 1 <= ms <= 1000
            ):
                raise ValueError("SSF 分段参数超出范围")
            last = segment
            total += count
            longest = max(longest, ms)
        if total != self.length or self.interval != single(longest / 1000):
            raise ValueError("SSF 点数或间隔不符")
        object.__setattr__(self, "parts", parts)

    @cached_property
    def points(self):
        result = []
        for segment, count, reads, div, ms in self.parts:
            spec = SweepStep(
                method="SSF",
                mode=4,
                length=count,
                full_scale=self.full_scale,
                adc_zero=self.adc_zero,
                adc_gain=self.adc_gain,
                interval=single(ms / 1000),
                overflow_at=single(10 * single(0.98)),
                sensitivity=self.sensitivity,
                positive="anodic",
                phase="sweep" if segment % 2 else "hold",
                divider=div,
                reads=reads,
            )
            result.extend((spec, i) for i in range(count))
        return tuple(result)

    @property
    def size(self):
        return max(p[2] for p in self.parts) * 4

    @property
    def divider(self):
        return [p[3] for p in self.parts]

    def at(self, index):
        if not 0 <= index < self.length:
            raise ValueError("SSF 读取点号越界")
        return self.points[index]

    def sample(self, raw, index, charge):
        spec, i = self.at(index)
        packet = spec.sample(raw, i + 1, charge if i else 0.0)
        # Preserve a large transient even if the sweep mean cancels out.
        levels = tuple(
            volts(word(raw[j : j + 4]), spec.divider, self.full_scale, self.adc_zero, self.adc_gain)
            for j in range(0, spec.size, 4)
        )
        return packet, levels, spec.overflow_at


def _timer(dt):
    reload, prescale, factor = _clock(dt)
    return reload, prescale, factor or 0


def build(pairs, sample_ms, increment):
    return _compile(pairs, sample_ms, increment, 0, False)


def _compile(pairs, sample_ms, increment, start_mv, variable):
    if type(start_mv) is not int or abs(start_mv) > 3276:
        raise ValueError("SSF 起始电位超出 DAC 范围")
    if (
        type(sample_ms) is not int
        or sample_ms not in (range(1, 1001) if variable else INTERVALS_MS)
        or type(increment) is not int
        or increment not in (range(1, 51) if variable else INCREMENTS)
    ):
        raise ValueError("请选择 SSF 的扫描增量和阶跃采样间隔")
    if not isinstance(pairs, list) or not 1 <= len(pairs) <= MAX_PAIRS:
        raise ValueError("SSF 需 1 至 6 组扫描与阶跃")
    positions = []
    elapsed = 0
    words = [0] * 152
    words[84:96] = [32768] * 12
    words[108:114] = [1] * 6
    dac = 32768 + 10 * start_mv
    words[114:117] = [37, dac, 32768]
    words[122] = RANGE
    words[130] = words[133] = 1
    words[132] = increment
    words[134] = 4
    words[139] = 2

    timers = []

    def enable(slot, n, clock, div):
        timers.append((slot, clock, div))
        words[48 + slot] = 4
        words[60 + slot] = div
        words[72 + slot] = n
        words[96 + slot] = 1

    for j, row in enumerate(pairs):
        if not isinstance(row, list) or len(row) != 5 or any(type(v) is not int for v in row):
            raise ValueError("每组需填写起点、终点、扫速、阶跃电位与时长，均用整数")
        start, end, rate, hold, ms = row
        if variable:
            if max(map(abs, (start, end, hold))) > 3276 or not 0 <= ms <= 10000000:
                raise ValueError(f"第 {j + 1} 组电位或时长超出编码范围")
            if not 8 <= rate <= 200 or 1000 * increment % rate or 1000 * increment // rate > 1000:
                raise ValueError("SSF 累积模式限 8–200 mV/s 且每个扫描点为 1–1000 整毫秒")
        elif (
            any(abs(v) > MAX_MV for v in (start, end, hold)) or rate not in RATES or not 0 <= ms <= MAX_MS
        ):
            raise ValueError(f"第 {j + 1} 组电位限 ±10 mV，请核对扫速与时长")
        slot = 2 * j
        words[84 + slot : 86 + slot] = [32768 + 10 * start, 32768 + 10 * hold]
        words[108 + j] = int(end >= start)
        span = abs(end - start)
        if span:
            if span < 11 or span % increment:
                raise ValueError(f"第 {slot + 1} 段需跨越至少 11 mV 且能整除扫描增量，起终点相同可跳过")
            clock = _timer(single(single(0.0001) / single(rate / 1000)))
            div = 50000 // rate
            enable(slot, span, clock, div)
            words[135] = 10
            sign = 1 if end > start else -1
            x = single(start / 1000)
            dx = single(sign * increment / 1000)
            dt = 1000 * increment // rate
            for i in range(1, span // increment + 1):
                elapsed += dt
                x = single(x + dx)
                positions.append(
                    Position(
                        slot + 1, i, elapsed, x, start + sign * i * increment, dt, 10 * div, increment
                    )
                )
        if ms:
            if ms < 3 * sample_ms or ms % sample_ms:
                raise ValueError(f"第 {slot + 2} 段至少 3 个整间隔，时长填 0 可跳过")
            dt = single(sample_ms / 1000)
            div = min(65535, int(single((dt - 4 * single(0.0001)) / single(2e-6))))
            n = ms // sample_ms
            ratio = single(ms / 1000) / dt
            if n > 65535 or ratio < 3 or int(ratio + 0.001) != n:
                raise ValueError(f"第 {slot + 2} 段按原厂精度点数不符、不足 3 点或超出 16 位计数")
            enable(slot + 1, n, _timer(dt), div)
            for i in range(1, n + 1):
                elapsed += sample_ms
                positions.append(Position(slot + 2, i, elapsed, single(i * dt), hold, sample_ms, div, 1))
        if variable and len(positions) > 256000:
            raise ValueError("SSF 总点数超过原厂接收缓存")
        if not variable and (elapsed > MAX_MS or len(positions) > MAX_POINTS):
            raise ValueError("SSF 内置电阻检查限 30 秒、600 点")
    # The native builder visits all sweeps, then all holds. Clocks using
    # the short timer leave the preceding long-timer factor unchanged.
    factor = 0
    for slot, clock, div in sorted(timers, key=lambda row: row[0] % 2):
        reload, prescale, current = clock
        factor = current or factor
        words[4 * slot : 4 * slot + 3] = words[124:127] = [reload, prescale, factor]
        words[136] = div
    if len(positions) < 2:
        raise ValueError("至少启用一段扫描或阶跃")
    # The longest interval sets the receive timeout only. The X axis
    # accumulates the actual per-segment intervals in integer milliseconds.
    limit = max(p.interval_ms for p in positions) / 1000
    timing = Timing(single(limit), len(positions), 4, *words[124:127], words[136], 0)
    band = 4 if increment <= 2 else 5 if increment < 30 or any(row[2] > 50 for row in pairs) else 6
    base = _setup(
        5 if increment >= 30 else 3,
        dac,
        band,
        second_filter=3 if increment <= 2 else 4 if increment < 30 else 5,
    )
    setup = (*base[:17], *base[9:11], *base[17:])
    return Program(
        "SSF",
        start_mv,
        limit,
        len(positions),
        timing,
        setup,
        _packet(81, *words),
        _finish(),
        pairs=tuple(map(tuple, pairs)),
        sample_ms=sample_ms,
        increment=increment,
        positions=tuple(positions),
        variable=variable,
        width=max(abs(start_mv), *(abs(row[j]) for row in pairs for j in (0, 1, 3))) if variable else 0,
    )


def compile_plan(settings):
    if (
        set(settings) != {"method", "start_mv", "pairs", "sample_ms", "increment"}
        or settings["method"] != "SSF"
    ):
        raise ValueError("SSF 扫描阶跃计划不完整或有多余选项")
    return _compile(
        settings["pairs"], settings["sample_ms"], settings["increment"], settings["start_mv"], True
    )


def resolve(settings):
    if "start_mv" in settings:
        p = compile_plan(settings)
        if p.width > 20:
            raise ValueError("当前电阻夹具 SSF 各段限 ±20 mV")
        if p.count > 4000 or p.duration >= 3600:
            raise ValueError("当前 SSF 采集缓存限 4000 点，采集时长须短于 1 小时")
        return p
    if set(settings) != {"method", "pairs", "sample_ms", "increment"} or settings["method"] != "SSF":
        raise ValueError("SSF 检查参数不完整或有多余选项")
    return build(settings["pairs"], settings["sample_ms"], settings["increment"])
