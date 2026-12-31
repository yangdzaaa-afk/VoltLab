"""Six-phase IPAD timing, slope encoding and calibrated startup.

The first/last 10 ms windows, scan slope and timer counter use different
rounding rules. Keep the native 32-bit ADC sum within the proven domain.
"""

from dataclasses import dataclass

from ..decoders.adc import single
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from . import dac, native_adc
from .common import RANGE, Internal, _finish, _setup, input_setup
from .common import Program as Native

MINIMUM_MS = (50, 150, 150, 50, 50, 50)
MAX_MV = 10
MAX_MS = 30000
MAX_SCAN_MS = 980
MAX_CYCLES = MAX_MS // sum(MINIMUM_MS)
TICK = single(0.000015259)
EDGE = single(0.01)
EPS = single(0.001)
DAC = single(0.0001)


@dataclass(frozen=True, kw_only=True)
class Program(Internal):
    levels: tuple[int, ...]
    durations: tuple[int, ...]
    windows: tuple[int, ...]
    variable: bool = False

    @property
    def pulse(self):
        return True

    def settings(self):
        return dict(
            method=self.method,
            **({"phase_mv": list(self.levels)} if self.variable else {"levels": list(self.levels)}),
            durations_ms=list(self.durations),
            cycles=self.count,
        )

    @property
    def window_ms(self):
        return self.durations[1] + self.durations[2] + 20


def _slope(start, end, ticks):
    # 0x70D3D0 converts a signed floating increment to an unsigned 16.16
    # value before truncation. Negative fractions therefore round down.
    delta = single((single(end / 1000) - single(start / 1000)) / ticks)
    value = int(delta / DAC * 65536 + (2**32 if delta < 0 else 0))
    return value >> 16, value & 65535


def _program(levels, times, cycles, code, initial, ratio):
    """Use the same slot 85 arithmetic for fixture and sample targets."""
    # Preserve the 21.02 sum of six binary32 times before rounding once.
    interval = single(sum(times))
    scans = [single(t / TICK) for t in times[1:3]]
    edge = int(EDGE / TICK + EPS)
    windows = (edge, int(scans[0] + EPS), int(scans[1] + EPS), edge)
    divider = sum(windows)
    if not 1 <= divider <= 65535:
        raise ValueError("IPAD 累积计数超出 16 位")
    words = [0] * 152
    for pos, duration in (
        (0, single(times[0] - EDGE)),
        (4, TICK),
        (12, single(times[3] - EDGE)),
        (16, times[4]),
        (20, times[5]),
    ):
        reload, prescale, factor = _clock(duration)
        # 0x74E640 leaves the previous factor untouched for the short tick.
        words[pos : pos + 3] = [reload, prescale, factor if factor is not None else words[2]]
    for i, n in enumerate(scans):
        words[49 + i], words[61 + i] = _slope(levels[i], levels[i + 1], n)
    words[72:76] = windows
    words[84:90] = [native_adc.level(v, code) for v in levels]
    words[114:117] = [37, words[84], 32768]
    words[120:124] = [words[50], words[62], min(code, 9), int(code == 12)]
    words[124:127] = words[20:23]
    words[130:137] = [cycles, 0, 1, 1, 0, 0, divider]
    words[139:141] = [cycles, int(single(initial) < 0)]
    timing = Timing(interval, cycles, 4, *words[20:23], divider, 0)
    base = input_setup(code, _setup(1, 32768, 0))
    base[10] = (_packet(4, dac.bias(initial, ratio)[0]), 2)
    setup = (*base[:17], (_packet(3, words[84]), 2), (_packet(4, 32768), 2), *base[17:])
    return timing, setup, words, windows


@dataclass(frozen=True, kw_only=True)
class Capture(Native):
    levels: tuple
    seconds: tuple
    windows: tuple
    edges: tuple


def encode(levels, seconds, count, code, ratio):
    """Six phases, a monitored initial level, and one integrated frame per cycle."""
    if (
        type(count) is not int
        or not 5 <= count <= 65535
        or type(code) is not int
        or code not in range(1, 13)
        or len(levels) != 6
        or len(seconds) != 6
        or any(not abs(v) <= 3.276 for v in levels)
        or any(not lo / 1000 <= value <= 1 for value, lo in zip(seconds, MINIMUM_MS, strict=True))
    ):
        raise ValueError("请核对 IPAD 六段电位、时长、循环次数及灵敏度")
    timing, setup, words, windows = _program(
        tuple(v * 1000 for v in levels), tuple(map(single, seconds)), count, code, levels[0], ratio
    )
    actual = tuple((x - 32768) / 10000 for x in words[84:90])
    # Bound the end of each programmed sweep, including timer and signed
    # 16.16 slope truncation. Include both a held and a reloaded vertex.
    edges = []
    for i in (0, 1):
        slope = (words[49 + i] << 16) + words[61 + i]
        if slope >= 2**31:
            slope -= 2**32
        step = windows[1 + i] * slope / (65536 * 10000)
        if i:
            edges.append(edges[0] + step)
        edges.append(actual[i] + step)
    if any(not -3.2768 <= v <= 3.2767 for v in edges):
        raise ValueError("IPAD 数字斜率的终点超出输出字范围")
    return Capture(
        timing,
        setup,
        _packet(85, *words),
        _finish(),
        reads=3,
        levels=actual,
        seconds=tuple(seconds),
        windows=windows,
        edges=tuple(edges),
    )


def build(levels, durations_ms, cycles):
    return _compile(levels, durations_ms, cycles, False)


def _compile(levels, durations_ms, cycles, variable):
    if type(cycles) is not int or not 5 <= cycles <= (65535 if variable else MAX_CYCLES):
        raise ValueError("IPAD 重复次数超出范围")
    if (
        not isinstance(levels, list)
        or not isinstance(durations_ms, list)
        or len(levels) != 6
        or len(durations_ms) != 6
    ):
        raise ValueError("IPAD 需六段电位和时长")
    limit = 3276 if variable else MAX_MV
    if any(type(x) is not int or abs(x) > limit for x in levels):
        raise ValueError(f"IPAD 各段电位限 ±{limit} mV 范围内的整数")
    if any(
        type(x) is not int or not lo <= x <= 1000 for x, lo in zip(durations_ms, MINIMUM_MS, strict=True)
    ):
        raise ValueError("IPAD 扫描段需 150 至 1000 ms，其余各段需 50 至 1000 ms")
    if sum(durations_ms[1:3]) > MAX_SCAN_MS:
        raise ValueError("正反两段扫描合计最多 980 ms，避免累积计数超出已核对范围")
    period = sum(durations_ms)
    if not variable and period * cycles > MAX_MS:
        raise ValueError("IPAD 内置电阻检查总时长不超过 30 秒")
    times = tuple(single(ms / 1000) for ms in durations_ms)
    timing, setup, words, windows = _program(levels, times, cycles, RANGE, 0, 1.0)
    return Program(
        "IPAD",
        0,
        period / 1000,
        cycles,
        timing,
        setup,
        _packet(85, *words),
        _finish(),
        period_ms=period,
        levels=tuple(levels),
        durations=tuple(durations_ms),
        windows=windows,
        variable=variable,
        width=max(map(abs, levels)) if variable else 0,
    )


def compile_plan(settings):
    if set(settings) != {"method", "phase_mv", "durations_ms", "cycles"} or settings["method"] != "IPAD":
        raise ValueError("IPAD 六段计划不完整或有多余选项")
    return _compile(settings["phase_mv"], settings["durations_ms"], settings["cycles"], True)


def resolve(settings):
    if "phase_mv" in settings:
        p = compile_plan(settings)
        if p.width > 20:
            raise ValueError("当前电阻夹具 IPAD 各段限 ±20 mV")
        if p.count > 4000 or p.period_ms * p.count >= 3600000:
            raise ValueError("当前 IPAD 采集缓存限 4000 轮，采集时长须短于 1 小时")
        return p
    if set(settings) != {"method", "levels", "durations_ms", "cycles"} or settings["method"] != "IPAD":
        raise ValueError("IPAD 检查参数不完整或有多余选项")
    return build(settings["levels"], settings["durations_ms"], settings["cycles"])
