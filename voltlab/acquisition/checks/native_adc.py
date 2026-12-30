"""Physical CHI660E 21.02 ADC programs. These functions never choose a load.

Generate the fixed-range primary and settings *before* either relay path.
Do not silently thin a sweep to fit the host's 4000-point recording buffer.
"""

from dataclasses import dataclass, replace

from .. import ocpt_run
from ..decoders.adc import single
from ..ocpt import Timing, _clock
from .common import _finish, _setup, input_setup


@dataclass(frozen=True)
class Program:
    timing: Timing
    setup: tuple
    request: bytes
    finish: tuple
    reads: int = 1


def _range(mv, code):
    if (
        type(mv) is not int
        or not -3276 <= mv <= 3276
        or type(code) is not int
        or code not in range(1, 13)
    ):
        raise ValueError("电位超出当前 DAC 字映射或固定灵敏度未核对")
    return 32768 + 10 * mv, min(code, 9)


def sweep(method, start, lo, hi, legs, up, rate, step, code):
    if (
        method not in ("CV", "LSV")
        or type(up) is not bool
        or any(type(x) is not int for x in (start, lo, hi, legs, rate, step))
        or not -3276 <= lo <= start <= hi <= 3276
        or not 1 <= legs <= 65535
        or not 1 <= rate <= 200
        or not 1 <= step <= min(hi - lo, 65535)
    ):
        raise ValueError("当前已核对整数毫伏、1–200 mV/s 整数扫速及有效方向和段数")
    dac, relay = _range(start, code)
    first = hi - start if up else start - lo
    span = hi - lo
    if span <= 10 or first <= 0 or method == "LSV" and (legs != 1 or first != span):
        raise ValueError("扫描首段或跨度与方向不符，当前已核对跨度大于 10 mV")
    total = first + span * (legs - 1)
    if total > 4000 * step:
        raise ValueError("21.02 在此路径会自动增大采样间隔，未改动输入。请明确调整步长或段数")
    count = total // step
    if count < 2 or first % step or span % step:
        raise ValueError("首段和整段需匹配整数采样步长，至少两点")
    clock, prescale, factor = _clock(single(single(0.0001) / single(rate / 1000)))
    mode = 5 if rate <= 7 else 4
    words = [0] * 37
    words[0], words[1], words[7] = dac, 32768, relay
    words[8] = int(code == 12)
    words[9:12] = [clock, prescale, factor or 0]
    words[15] = count
    words[17:22] = [first, span, mode, 10, 50000 // rate]
    words[24:26] = [legs, int(up)]
    timing = Timing(single(step / rate), count, mode, clock, prescale, factor or 0, 10 * words[21], 0)
    k = 7 if rate <= 5 else 6 if rate <= 50 else 5
    pole = 7 if rate == 1 else 6 if rate <= 10 else 5 if rate <= 100 else 3
    band = min(6, (12 if rate == 1 else 11 if rate <= 10 else 10 if rate <= 100 else 9) - relay)
    setup = input_setup(code, _setup(k, dac, band, pole))
    if rate == 1:
        setup[14] = (setup[14][0], 1000)
    return Program(timing, tuple(setup), ocpt_run._packet(13, *words), _finish(), step)


def timed(mv, ms, count, code):
    dac, relay = _range(mv, code)
    if type(ms) is not int or type(count) is not int or not 2 <= count <= 0xFFFFFFFF:
        raise ValueError("i-t 需要整数毫秒间隔、完整周期和可写入的点数")
    interval = ms / 1000
    if interval not in ocpt_run.FILTER:
        raise ValueError("尚未核对该 i-t 时钟对应的滤波参数")
    timer = replace(ocpt_run.plan(interval, 2), count=count)
    band = min(6, (9 if ms == 20 else 10 if ms <= 250 else 11) - relay)
    setup = input_setup(code, _setup(ocpt_run.FILTER[interval], dac, band))
    request = ocpt_run._series(
        timer, dac=dac, range_code=relay, direction=int(mv < 0), special_range=code == 12
    )
    return Program(timer, tuple(setup), request, _finish())
