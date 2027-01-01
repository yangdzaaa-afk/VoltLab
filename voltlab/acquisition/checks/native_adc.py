"""Physical CHI660E 21.02 ADC programs. These functions never choose a load.

Generate the fixed-range primary and settings *before* either relay path.
Do not silently thin a sweep or round away its last sample.
"""

from dataclasses import replace
from math import isfinite
from struct import pack, unpack_from

from .. import ocpt_run
from ..decoders.adc import single
from ..ocpt import Timing, _clock, timing
from . import dac as dc
from . import galvanostatic
from .common import Program as Program
from .common import _finish, _setup, input_setup
from .common import step_input as step_input


def level(millivolts, code):
    """Single-word DC path. Preserve the original sub-mV conversion after rebasing."""
    _range(0, code)
    if type(millivolts) not in (int, float) or not -3276.8 <= millivolts <= 3276.7:
        raise ValueError("阶跃电位超出已核对的 DAC 编码范围")
    return galvanostatic.dac(millivolts / 1000)


def _range(mv, code):
    if (
        type(mv) is not int
        or not -3276 <= mv <= 3276
        or type(code) is not int
        or code not in range(1, 13)
    ):
        raise ValueError("电位超出当前 DAC 字映射或固定灵敏度未核对")
    return 32768 + 10 * mv, min(code, 9)


# The constructor's smaller history buffer is 256000. The old 4000
# boundary came from the reduced emulator, not the physical scan counter.
MAX_SCAN_POINTS = 256_000


def scan_count(start, lo, hi, legs, up, step):
    """The editor grid and 21.02 slot 13 must agree without losing points."""
    first = hi - start if up else start - lo
    span = hi - lo
    count = (first + span * (legs - 1)) // step
    if count < 2 or first % step or span % step:
        raise ValueError("首段和整段需匹配整数采样步长，至少两点")
    # 0x713D79–0x713E3A stores the first leg and total in binary32.
    # 0x715C75–0x715CFA divides by the effective grouped ADC increment
    # and truncates after adding 0.001, not half a point.
    a, low, high = (single(v / 1000) for v in (start, lo, hi))
    lead = single(high - a if up else a - low)
    width = high - low
    if count > MAX_SCAN_POINTS or single(lead + width * (legs - 1)) > MAX_SCAN_POINTS * single(
        step / 1000
    ):
        raise ValueError("扫描超过原厂未合并缓冲区，未改动输入。请明确调整步长或段数")
    delta = single(single(0.001) * step)
    native = int(lead / delta + width / delta * (legs - 1) + single(0.001))
    if native != count:
        raise ValueError(
            f"原厂单精度请求为 {native} 点，输入需要 {count} 点。请调整步长或段数以保留完整末段"
        )
    return count


def sweep(method, start, lo, hi, legs, up, rate, step, code, *, automatic=False, origin_v=None):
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
    # CHI660E Auto Sens is documented below 0.01 V/s. The 10 mV/s
    # boundary was measured on this bench for both methods. Generating
    # a mode-14 body at a faster rate does not establish the actual clock.
    if type(automatic) is not bool or automatic and rate > 10:
        raise ValueError(f"{method} 自动量程仅核对至 10 mV/s。更快扫描请明确选择固定灵敏度")
    dac, relay = _range(start, code)
    if origin_v is not None:
        if (
            not isfinite(origin_v)
            or abs(origin_v * 1000 - start) > 0.500000001
            or single(origin_v + (lo - start) / 1000) < -single(3.2767)
            or single(origin_v + (hi - start) / 1000) > single(3.2767)
        ):
            raise ValueError("连续扫描超出当前已核对的 DAC 路径")
        dac = galvanostatic.dac(origin_v)
    # 21.02 always starts slow auto scans on relay 3. This is independent
    # of the last manual selection in the editor.
    if automatic:
        code = relay = 3
    first = hi - start if up else start - lo
    span = hi - lo
    if span <= 10 or first <= 0 or method == "LSV" and (legs != 1 or first != span):
        raise ValueError("扫描首段或跨度与方向不符，当前已核对跨度大于 10 mV")
    count = scan_count(start, lo, hi, legs, up, step)
    clock, prescale, factor = _clock(single(single(0.0001) / single(rate / 1000)))
    mode = 5 if rate <= 7 else 4
    words = [0] * 37
    words[0], words[1], words[7] = dac, 32768, relay
    words[8] = int(code == 12)
    words[9:12] = [clock, prescale, factor or 0]
    words[15:17] = [count & 0xFFFF, count >> 16]
    words[17:22] = [first, span, mode, 10, 50000 // rate]
    words[24:26] = [legs, int(up)]

    k = 7 if rate <= 5 else 6 if rate <= 50 else 5
    pole = 7 if rate == 1 else 6 if rate <= 10 else 5 if rate <= 100 else 3
    band = min(6, (12 if rate == 1 else 11 if rate <= 10 else 10 if rate <= 100 else 9) - relay)
    setup = input_setup(code, _setup(k, dac, band, pole))
    if automatic:
        mode = 14
        power = 15 - sum(rate >= edge for edge in (2, 3, 6, 12, 22, 52))
        words[19], words[21], words[22] = mode, 1 << power, power
        setup = input_setup(3, _setup(3, dac, 0, pole, second_filter=4))
        setup[6] = (ocpt_run._packet(145, 1), 0)
        setup.append((ocpt_run._packet(6, pole, 4, 5), 100))
    timing = Timing(
        single(step / rate),
        count,
        mode,
        clock,
        prescale,
        factor or 0,
        1 if automatic else 10 * words[21],
        0,
    )
    if rate == 1:
        setup[14] = (setup[14][0], 1000)
    return Program(timing, tuple(setup), ocpt_run._packet(13, *words), _finish(), step)


# Legacy fixture plans express accumulated ADC timing in whole milliseconds.
TIMED_MS = range(11, 50_001)


# CHI 21.02 compacts the PC history in pairs at this row count. The
# device still receives the full 32-bit count and sends each conversion.
IT_HISTORY_ROWS = 256_000
# Separate from the history window. 21.02 doubles dt on a buffered
# acquisition if its count exceeds the controller's capacity field.
IT_BUFFER_POINTS = 262_120


def timed_storage(tick, seconds):
    """Describe host rounding at the original settings boundary, not a new clock.

    VoltLab uses the integer number of complete cycles explicitly requested
    by the user. Binary32 duration divided by binary32 spacing can truncate
    one cycle earlier on the original host. Never change the interval or add
    a fictitious last row after an incomplete transfer.
    """
    host_count = int(single(float(seconds)) / tick.interval + single(0.01))
    if host_count == tick.count and tick.count < IT_HISTORY_ROWS:
        return {}
    return dict(
        timedStorage=dict(
            hostRequestPoints=host_count,
            hostHistoryRows=IT_HISTORY_ROWS,
            sampleBytes=max(2, tick.mode),
        )
    )


def timed(mv, ms, count, code):
    if type(ms) is not int or ms not in TIMED_MS:
        raise ValueError("i-t 积分时钟需 11–50000 ms，短周期使用另一种读数格式")
    return _timed_us(mv, ms * 1000, count, code)


def _timed_us(mv, us, count, code):
    """21.02 slot 26 readout formats, independent of a connected load."""
    dac, relay = _range(mv, code)
    if type(count) is not int or not 2 <= count <= 0xFFFFFFFF:
        raise ValueError("i-t 需要至少两个完整周期和可写入的点数")
    if type(us) is not int or not 1 <= us <= 50_000_000:
        raise ValueError("i-t 采样间隔须在 1 µs 至 50 s 之间")
    if us < 350 and count > IT_BUFFER_POINTS:
        raise ValueError("i-t 缓冲读数超过 262120 点，原厂会放大间隔。请缩短时长或明确调整间隔")
    # Reject off-grid input instead of implicitly rounding up a physical clock.
    step = 1 if us < 10 else 5 if us < 100 else 50 if us < 1000 else 100 if us <= 10_000 else 1
    if us % step:
        raise ValueError(f"i-t 在该时段以 {step} µs 为步长，请确认采样间隔")
    interval = us / 1_000_000
    tick = timing(interval, 2 * interval, single(0.00199999) / 6, IT_BUFFER_POINTS, 2e-6, 0.0001, 50)
    # The short clock is rounded on the host's binary32 grid. Its two
    # integration words are a power and exponent, not a raw-code divisor.
    if not (
        us <= 10_000
        and tick.mode == (0 if us <= 8 else 1 if us < 350 else 2)
        and round(tick.interval * 1_000_000) == us
        or us > 10_000
        and tick.mode in (4, 5)
        and tick.factor is not None
        and single(interval) == tick.interval
    ):
        raise ValueError("i-t 计时模式或采样间隔不一致")
    timer = replace(tick, count=count, low=1, high=0) if tick.mode == 0 else replace(tick, count=count)
    # First integer microsecond selecting each external 21.02 filter.
    edges = (300, 3000, 29994, 299932, 2999311, 29993103)
    band = 0 if us < 30 else max(0, min(6, 7 + sum(us >= edge for edge in edges) - relay))
    if us < 1000:
        k = second = 1 if us < 10 else 2 if us < 100 else 3
    else:
        k = 3 if us < 9998 else 5 if us < 99978 else 6 if us < 999771 else 7
        second = 4 if us < 9998 else k if us < 9997701 else 8
    setup = input_setup(code, _setup(k, dac, band, second_filter=second))
    # For these short periods the original keeps the requested sensitivity
    # by using the preceding relay with an extra gain stage in slot 8.
    if (code == 6 and us == 1) or (code == 7 and us <= 10) or (code == 8 and us <= 100):
        relay -= 1
        setup[2] = (ocpt_run._packet(0, relay), setup[2][1])
        setup[3] = (ocpt_run._packet(8, 0, 0, 1), setup[3][1])
    request = ocpt_run._series(
        timer, dac=dac, range_code=relay, direction=int(mv < 0), special_range=code == 12
    )
    return Program(timer, tuple(setup), request, _finish())


def timed_voltage(volts, ms, count, code, *, ratio):
    if type(ms) is not int:
        raise ValueError("i-t 需要整数毫秒间隔")
    return timed_voltage_us(volts, ms * 1000, count, code, ratio=ratio)


def timed_voltage_us(volts, us, count, code, *, ratio):
    """21.02 external i-t. Slots 3/4 must agree with all three words in slot 26."""
    if type(volts) not in (float, int) or not isfinite(volts) or abs(volts) > 10:
        raise ValueError("i-t 相对实际参比的电位范围为 ±10 V")
    base = _timed_us(0, us, count, code)
    if abs(single(volts)) <= single(3.2767):
        primary, high, low = galvanostatic.dac(volts), 32768, 0
    else:
        primary = 32768
        high, low = dc.bias(volts, ratio)
    words = {3: primary, 4: high}

    def update(packet):
        slot = int.from_bytes(packet[:2], "little")
        return ocpt_run._packet(slot, words[slot]) if slot in words else packet

    setup = tuple((update(packet), wait) for packet, wait in base.setup)
    request = ocpt_run._series(
        base.timing,
        dac=primary,
        range_code=unpack_from("<H", base.request, 18)[0],
        direction=int(single(volts) < 0),
        special_range=code == 12,
    )
    request = request[:6] + pack("<HH", high, low) + request[10:]
    return replace(base, setup=setup, request=request)


def timed_setpoint(program, ratio):
    """Digital setpoint for the decoded request, never a measured terminal voltage."""
    primary, high, low = unpack_from("<HHH", program.request, 4)
    if (high, low) == (32768, 0):
        return (primary - 32768) / 10000
    if primary != 32768:
        raise ValueError("电位指令包含冲突的 DAC 档位")
    return (high - 32768 + low / 65536) * (10 * dc.scale(ratio) / 32767)


# First binary32 time interval selecting each filter, for the 21.02 660E
# settings routine. The two filter commands differ at both ends of the range.
OCP_FILTERS = tuple(
    unpack_from("<f", pack("<I", i))[0] for i in (0x3C23CD66, 0x3DCCC0BF, 0x3F7FF0EF, 0x411FF695)
)


def open_circuit(interval, seconds):
    """Open circuit is a voltage input. Neither alert bounds nor area drive the DAC."""
    if not 0.0025 <= interval <= 50 or not 1 <= seconds <= 500000:
        raise ValueError("开路电位间隔或记录时长不在原厂设置范围内")
    # Cache only the physical timing and accumulation constants. The count
    # is a separate pair of words derived from the requested full duration.
    t = timing(interval, 2 * interval, single(0.00199999) / 6, 60000, 2e-6, 0.0001, 50)
    if t.mode not in (2, 4, 5) or (
        interval < 0.01 and abs(interval * 10000 - round(interval * 10000)) > 1e-7
    ):
        raise ValueError("原厂会调整此开路采样间隔。10 ms 以下请按 0.1 ms 步进输入")
    n = int(single(seconds) / t.interval + single(0.01))
    if not 2 <= n <= 0xFFFFFFFF:
        raise ValueError("开路电位至少需要两个完整采样间隔")
    t = replace(t, count=n)
    band = sum(t.interval >= edge for edge in OCP_FILTERS)
    setup = ocpt_run.filter_setup((3, 5, 6, 7, 7)[band], 4 + band)
    return Program(t, setup, ocpt_run._series(t), ocpt_run.finish())
