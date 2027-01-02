"""Physical 660E staircase and Tafel scans, before selection of any terminals."""

from dataclasses import dataclass
from math import isfinite

from ..decoders.adc import single
from ..decoders.scan_axis import intervals
from ..ocpt import Timing, _clock
from ..requests import packet
from .common import Program, _finish, _setup, input_setup, step_input
from .dac import delta
from .galvanostatic import dac


@dataclass(frozen=True)
class Parameters:
    method: str
    start: float
    end: float
    step: float
    legs: int
    code: int
    period: float = 0
    sample: float = 0
    rate_uv_s: int = 0
    automatic: bool = False
    hold: float = 0


@dataclass(frozen=True, kw_only=True)
class Scan(Program):
    parameters: Parameters
    turnaround: tuple = ()


# First binary32 periods in each new settings branch of the 21.02 host.
_FILTERS = (
    0.0029993094503879547,
    0.029993103817105293,
    0.29993104934692383,
    2.9993104934692383,
    29.99310302734375,
)
_MAX_STAIR_DIVIDER = 0xFFFF00
MAX_STAIR_WINDOW = _MAX_STAIR_DIVIDER / 500_000


def step_filters(seconds):
    """SCV uses the full step, DNPV uses pulse one before its ADC window."""
    ix = sum(single(seconds) >= bound for bound in _FILTERS)
    return (3, 3, 5, 6, 7, 7)[ix], 8 + ix, 3 + ix


def staircase_clock(period):
    reload, prescale, factor = _clock(single(period))
    # The 21.02 timer wraps the dividend, not the multiplier, at 2**32
    # prescaled ticks. 600 s then means 84.5947872 s. The full-width
    # correction still needs an independently timed controller trace.
    if (factor or 0) > 65536:
        raise ValueError("SCV 原厂长周期时钟溢出。超过约 515.396 s 的周期只可预览，未启动采集")
    return (65536 - reload) * (factor or 1) * (12 if prescale in (1, 3) else 1) / 1e8


def _staircase(p, w):
    if (
        p.automatic
        or p.hold
        or p.rate_uv_s
        or not 1 <= p.legs <= 1000
        or not 0.001 <= p.period <= 2500
        or not 0.0001 <= p.sample <= min(50, p.period / 2)
    ):
        raise ValueError("SCV 请核对段数、周期和采样窗，采样窗不得超过半周期")
    per = intervals("SCV", p.start, p.end, p.step)
    count = per * p.legs
    if count > 65535:
        raise ValueError("原厂将在每段合并台阶，当前仅支持未合并的 65535 点。请明确调整步长或段数")
    w[3:7] = [*delta(p.step), *delta(-p.step)]
    w[15], w[17], w[18] = per, 1, count
    tick, window = single(p.period), single(p.sample)
    staircase_clock(tick)
    div = min(_MAX_STAIR_DIVIDER, int(single(window / single(2e-6))))
    # The original host chooses the width from the window BEFORE integer
    # division. 511 microseconds still integrates 255 ticks, but uses 4 bytes.
    mode = 3 if window <= single(0.00051) else 4 if window <= single(0.13107) else 5
    if not 1 <= div <= 0xFFFFFF or div * 65535 >= 1 << (mode * 8):
        raise ValueError("阶梯采样窗超出 ADC 累积范围")
    pole, band, second = step_filters(tick)
    # 10 nA/V uses relay 7 plus the extra decade at the 1 ms boundary.
    fast = p.code == 8 and tick < 0.001000000280328095
    setup = step_input(pole, w[0], band, second, 7 if fast else p.code)
    if fast:
        w[7] = 7
        setup = (*setup[:3], (packet(8, 0, 0, 1), 5), *setup[4:])
    return 20, setup, tick, tick, count, mode, div, div


def _tafel(p, w):
    uv = p.rate_uv_s
    if (
        type(uv) is not int
        or not 1 <= uv <= 10_000
        or p.legs not in (1, 2)
        or p.step != 0.001
        or p.period
        or p.sample
    ):
        raise ValueError("Tafel 支持单程或往返，原厂每 1 mV 接收一次，扫速为 1–10000 µV/s")
    if p.hold and (p.legs != 2 or not 0 < p.hold <= 100000):
        raise ValueError("Tafel 停留需要两段往返扫描")
    span = abs(p.end - p.start) * 1000
    per = round(span)
    if abs(per - span) > 1e-7:
        raise ValueError("Tafel 单段须为完整的 1 mV 间隔，不自动移动终点")
    tick = single(single(0.0001) / single(uv / 1e6))
    w[15], w[17], w[18], w[20], w[23] = per, per, per, 10, 1
    pole = 7 if uv <= 1002 else 6
    secondary = 8 if uv <= 501 else 7 if uv <= 5011 else 6
    decade = 4 if uv <= 100 else 3 if uv <= 1002 else 2
    if p.automatic:
        power = 16 - sum(uv > x for x in (510, 1100, 2100, 5100))
        mode, div, total = 14, 1 << power, 1
        w[22] = power
        setup = input_setup(3, _setup(3, w[0], 0, pole, second_filter=4))
        setup[6] = (packet(145, 1), 0)
        setup.append((packet(6, pole, 4, 5), 100))
    else:
        # The 21.02 host rounds twice to binary32 (0x71E0B8–0x71E148)
        # before selecting the ADC width and truncating the 10-part sum.
        seconds = single(single(0.001) / single(uv / 1e6))
        cycles = single(seconds / single(2e-6))
        mode = 5 if cycles >= 65536 else 4
        div = int(single(min(16_711_425, cycles) / 10))
        total = 10 * div
        band = min(6, 9 + decade - min(9, p.code))
        setup = input_setup(p.code, _setup(min(7, secondary), w[0], band, pole, second_filter=secondary))
    setup[14] = (setup[14][0], 10**decade)
    return 13, tuple(setup), tick, single(1000 / uv), per * p.legs, mode, div, total


def encode(p):
    if (
        type(p) is not Parameters
        or p.method not in ("SCV", "TAFEL")
        or type(p.legs) is not int
        or type(p.code) is not int
        or not 1 <= p.code <= 12
        or type(p.automatic) is not bool
        or any(
            type(v) not in (int, float) or not isfinite(v)
            for v in (p.start, p.end, p.step, p.period, p.sample, p.hold)
        )
        or not all(-3.2768 <= v <= 3.2767 for v in (p.start, p.end))
    ):
        raise ValueError("请核对扫描段数、灵敏度和单 DAC 电位范围")
    if abs(p.start - p.end) <= 0.01000000001:
        raise ValueError("21.02 扫描跨度须大于 10 mV，较短扫描未进入主请求")
    w = [0] * 37
    code = 3 if p.automatic else p.code
    w[0], w[1], w[7], w[8] = dac(p.start), 32768, min(code, 9), int(code == 12)
    w[24:26] = [p.legs, int(p.end > p.start)]
    slot, setup, tick, interval, n, mode, div, total = (_staircase if p.method == "SCV" else _tafel)(p, w)
    if n < 2:
        raise ValueError("至少需要两个完整的采样点")
    r, prescale, factor = _clock(tick)
    w[9:13] = [r, prescale, (factor or 0) & 65535, (factor or 0) >> 16]
    w[19], w[21] = mode, div & 65535
    if mode != 14:
        w[22] = div >> 16
    timing = Timing(interval, n, mode, r, prescale, factor, total & 65535, total >> 16)
    turn = ()
    if slot == 13 and p.legs == 2:
        reverse = w.copy()
        reverse[0], reverse[25] = dac(p.end), int(p.start > p.end)
        turn = ((packet(3, reverse[0]), 2), (packet(4, 32768), 2), (packet(13, *reverse), 0))
    return Scan(timing, setup, packet(slot, *w), _finish(), parameters=p, turnaround=turn)


def at_vertex(program, last_code):
    """For mode 14 the return slot uses the last measured range, even for codes 10–12."""
    if not isinstance(program, Scan) or not program.turnaround:
        raise ValueError("当前扫描没有返程请求")
    if program.parameters.automatic:
        if type(last_code) is not int or not 0 <= last_code <= 12:
            raise ValueError("首段末档无效，不可启动返程")
        a, b, (request, ms) = program.turnaround
        return a, b, (request[:18] + last_code.to_bytes(2, "little") + request[20:], ms)
    if last_code is not None:
        raise ValueError("定量程扫描没有自动换档码")
    return program.turnaround
