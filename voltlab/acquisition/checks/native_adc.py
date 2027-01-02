"""Physical CHI660E 21.02 ADC programs. These functions never choose a load.

Generate the fixed-range primary and settings *before* either relay path.
Do not silently thin a sweep or round away its last sample.
"""

from dataclasses import dataclass, replace
from fractions import Fraction
from math import isfinite, log2
from struct import pack, unpack_from

from .. import ocpt_run
from ..decoders.adc import single
from ..ocpt import Timing, _clock, clock_plan, timing
from . import dac as dc
from . import galvanostatic, step_levels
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


def sweep_increment(step_mv, mode):
    """21.02 rounds the editor step, then rewrites it once more in mode 3."""
    if mode == 3 or step_mv < 1:
        return single(step_mv / 1000)
    return single(single(0.001) * step_mv)


def scan_count(start, lo, hi, legs, up, step, *, origin_v=None, end=None, centered_end_v=None, mode=None):
    """The editor grid and 21.02 slot 13 must agree without losing points."""
    first = hi - start if up else start - lo
    span = hi - lo
    count = (first + span * (legs - 1)) // step
    if count < 2 or first % step or span % step:
        raise ValueError("首段和整段需匹配完整采样步长，至少两点")
    # 0x713D79–0x713E3A stores the first leg and total in binary32.
    # 0x715C75–0x715CFA divides by the effective grouped ADC increment
    # and truncates after adding 0.001, not half a point.
    origin = start / 1000 if origin_v is None else origin_v

    def absolute(mv):
        if centered_end_v is not None and mv != start:
            return centered_end_v
        return single(origin + (mv - start) / 1000)

    a, low, high = map(absolute, (start, lo, hi))
    lead = single(high - a if up else a - low)
    width = high - low
    if count > MAX_SCAN_POINTS or single(lead + width * (legs - 1)) > MAX_SCAN_POINTS * sweep_increment(
        step, None
    ):
        raise ValueError("扫描超过原厂未合并缓冲区，未改动输入。请明确调整步长或段数")
    delta = sweep_increment(step, mode)
    native = int(lead / delta + width / delta * (legs - 1) + single(0.001))
    if end is not None:
        # 21.02 0x715D06. Only the count changes. Do not shrink the
        # vertices in the waveform or insert an artificial endpoint.
        last_up = up == bool(legs % 2)
        prev = start if legs == 1 else lo if last_up else hi
        if type(end) not in (int, Fraction) or not (prev < end <= hi if last_up else lo <= end < prev):
            raise ValueError("指定终点必须落在末段扫描方向内")
        stop = hi if last_up else lo
        skip = abs(stop - end)
        if skip % step or count - skip // step < 2:
            raise ValueError("指定终点须匹配完整采样步长且总计至少两点")
        count -= skip // step
        native -= int(abs(absolute(stop) - absolute(end)) / delta + single(0.001))
    if native != count:
        raise ValueError(
            f"原厂单精度请求为 {native} 点，输入需要 {count} 点。请调整步长或段数以保留完整末段"
        )
    return count


# First binary32 V/s assigned to each successive 21.02 filter band.
# Read independently at both sides of each change. Nominal decade
# cutoffs do not capture the slightly displaced logarithmic boundaries.
_SCAN_EDGES = (
    0.00010023052163887769,
    0.0005011526518501341,
    0.0010023051872849464,
    0.005011525936424732,
    0.010023053735494614,
    0.05011526867747307,
    0.10023053735494614,
    0.5011526942253113,
    1.0023056268692017,
    5.011528491973877,
    10.023056030273438,
)


def _scan_input(speed, code, dac, automatic, relay):
    band = sum(speed >= edge for edge in _SCAN_EDGES)
    pole = (7, 7, 7, 6, 6, 5, 5, 3, 3, 3, 3, 2)[band]
    if automatic:
        setup = input_setup(3, _setup(3, dac, 0, pole, second_filter=4))
        setup[6] = (ocpt_run._packet(145, 1), 0)
        setup.append((ocpt_run._packet(6, pole, 4, 5), 100))
    else:
        k = (7, 7, 7, 7, 6, 6, 5, 5, 3, 3, 3, 3)[band]
        channel = (13, 12, 12, 11, 11, 10, 10, 9, 9, 8, 8, 7)[band] - min(code, 9)
        second = (8, 8, 7, 7, 6, 6, 5, 5, 4, 4, 3, 3)[band]
        if speed >= 100.23056030273438:
            pole, channel, k, second = 1, 0, 2, 2
        elif 50.11528015136719 <= speed <= 100:
            k = second = 2
        setup = input_setup(code, _setup(k, dac, max(0, min(6, channel)), pole, second_filter=second))
    if code == 8 and relay == 7:
        setup[2] = (ocpt_run._packet(0, relay), 18)
        setup[3] = (ocpt_run._packet(8, 0, 0, 1), 5)
    setup[14] = (setup[14][0], (10000, 1000, 1000, 100, 100, 0, 0, 0, 0, 0, 0, 0)[band])
    return setup


def _paired_scan_data(speed, automatic, quantum_steps, fine):
    # 21.02 dual-input scan: the two ADCs share the integration window.
    # A 10- or 5-tick DAC interval contains eight or four active ticks.
    if 2 * speed > 0.2001:
        return 42, 1, 6, 1, 1
    tick = single(2e-6)
    if not automatic and (fine or speed < 0.0009999):
        dt = single(single(0.0001) / speed)
        divisor = min(16711425, int(single((dt - 5 * single(0.0001)) / 2 / tick)))
        return 46, divisor & 65535, divisor >> 16, divisor, quantum_steps
    raw = single(single(single(0.001) / speed) / 2 / tick)
    mode = 54 if automatic else 44 if raw < 65536 else 45
    base = int(single(min(65536 if automatic else 16711425, raw) / 10))
    return mode, base, 0, base * (8 if quantum_steps == 10 else 4), 1


def _scan_data(speed, automatic, quantum_steps, *, fine=False):
    """Slot 13 words 19/21/22, numerical divisor and conversions per mV."""
    # The last two words encode a filter on the direct and auto paths,
    # not an ADC divisor. The gain tag still belongs to every auto word.
    if automatic:
        power = 16 - sum(speed > edge for edge in (0.00051, 0.0011, 0.0021, 0.0051))
        return 14, (1 << power) & 65535, power, 1, 1
    if 0.2001 < speed < single(3.0006):
        power = 6 - sum(speed > edge for edge in (0.78125, 1.5625))
        return 2, 1, power, 1, 1
    # 0x715852 and 0x715A52. Preserve each binary32 store before
    # truncation. Mode 6 accumulates one value per DAC step, not per mV.
    tick = single(2e-6)
    if fine or speed < 0.0009999:
        dt = single(single(0.0001) / speed)
        divisor = min(16711425, int(single((dt - 5 * single(0.0001)) / tick)))
        return 6, divisor & 65535, divisor >> 16, divisor, quantum_steps
    raw = single(single(single(0.001) / speed) / tick)
    base = int(single(raw / 10))
    return 4 if raw < 65536 else 5, base, 0, base * quantum_steps, 1


@dataclass(frozen=True)
class Sweep(Program):
    # Two length fields in 21.02 may lose the last increment although
    # the origin, step and full set of sampling windows are exact.
    legacy_lengths: tuple | None = None
    buffered_rate: float | None = None


def sweep(
    method,
    start,
    lo,
    hi,
    legs,
    up,
    rate,
    step,
    code,
    *,
    automatic=False,
    auxiliary=False,
    origin_v=None,
    centered_end_v=None,
    end=None,
    ratio=1.0,
):
    # Distances are exact mV, independent of the shared RHE offset.
    # Fine CV and LSV store each DAC change, then average whole ADC words.
    fine = type(step) in (Fraction, float) and 0 < step < 1
    if fine:
        lo, hi, step, end = (
            Fraction(str(x)) if type(x) is float and isfinite(x) else x for x in (lo, hi, step, end)
        )
    grid = (int, Fraction) if fine else (int,)
    if (
        method not in ("CV", "LSV")
        or type(up) is not bool
        or type(start) is not int
        or type(legs) is not int
        or any(type(x) not in grid for x in (lo, hi, step))
        or not -10000 <= lo <= start <= hi <= 10000
        or not 1 <= legs <= 65535
        or type(rate) not in (float, int)
        or not 0.001 <= rate <= 500_000
        or not (Fraction(1, 10) if fine else 1) <= step <= min(hi - lo, 65535)
    ):
        raise ValueError("请核对扫描电位、段数和步长，高速缓存预览已核对至 500 V/s")
    # CHI660E Auto Sens is documented below 0.01 V/s. The 10 mV/s
    # boundary was measured on this bench for both methods. Generating
    # a mode-14 body at a faster rate does not establish the actual clock.
    if type(automatic) is not bool or automatic and rate > 10:
        raise ValueError(f"{method} 自动量程仅核对至 10 mV/s。更快扫描请明确选择固定灵敏度")
    if type(auxiliary) is not bool or auxiliary and rate >= 250:
        raise ValueError(f"{method} 同步辅助输入要求扫速低于 250 mV/s")
    _, relay = _range(0, code)
    origin = float(start) if origin_v is None else 1000 * origin_v
    if not isfinite(origin) or abs(origin - start) > 0.500000001:
        raise ValueError("扫描起点与实际参比换算不符")
    targets = origin + (lo - start), origin + (hi - start)
    if centered_end_v is not None:
        # 0x705B95. Both endpoints are independently rounded to binary32.
        # Deriving the far end from the rounded start perturbs slot 13's
        # fractional bias word. Distances still use the exact entered grid.
        if method != "LSV" or not isfinite(centered_end_v) or (1000 * centered_end_v > origin) != up:
            raise ValueError("开路居中扫描方向与计划不符")
        targets = tuple(sorted((origin, 1000 * centered_end_v)))
    levels = step_levels.encode(origin, targets, ratio)
    quantum_steps = 5 if levels.coarse else 10
    if fine:
        if (step * quantum_steps).denominator != 1:
            raise ValueError(
                f"{method} 当前电位跨度使用 {1 / quantum_steps:g} mV 档，采样步长应为其整数倍"
            )
        if automatic:
            raise ValueError(f"{method} 小于 1 mV 的采样窗需要固定灵敏度，自动量程按整毫伏读数")
    if automatic:
        code = relay = 3
    first = hi - start if up else start - lo
    span = hi - lo
    if span <= 10 or first <= 0 or method == "LSV" and (legs != 1 or first != span or end is not None):
        raise ValueError("扫描首段或跨度与方向不符，当前已核对跨度大于 10 mV")
    speed = single(rate / 1000)
    # 21.02 changes the relay for 10 nA/V at 59 V/s, retaining the
    # entered sensitivity in its numerical conversion.
    if speed >= 59 and code == 8:
        relay = 7
    clock, prescale, factor = _clock(single(single(0.0002 if levels.coarse else 0.0001) / speed))
    direct = speed > single(3.0006)
    buffered_rate = None
    if direct:
        # 21.02 0x714CCC–0x715431. Both branches return one word per
        # interval. Only mode 3 keeps reading while the sweep progresses.
        # Decide before 0x714D97 rewrites the increment. At 15 V/s and
        # 5 mV, reversing the two operations selects the wrong route.
        mode = 3 if speed < 25 and speed / sweep_increment(step, None) < 3000 else 1
        low = int(step)
        high = 4 - sum(speed > edge for edge in (3.125, 6.25, 12.5))
        divisor = multiplier = 1
        if mode == 1:
            # 0x715021: replace the editor rate only beyond 0.5% error.
            actual = single(1e8 / (65536 - clock) * single(0.001 / quantum_steps))
            buffered_rate = actual if abs(actual - speed) > 0.005 * speed else speed
            if buffered_rate > 25.1:
                # 0x715251: lengths AND interval now count DAC ticks.
                multiplier = quantum_steps
                quantum_steps, low, high = int(step * multiplier), 1, 0
                if span * multiplier > 65535:
                    raise ValueError("高速扫描跨度超过单个长度字，不能截断")
    else:
        readout = _paired_scan_data if auxiliary else _scan_data
        mode, low, high, divisor, multiplier = readout(speed, automatic, quantum_steps, fine=fine)
    if fine and (mode not in (6, 46) or divisor < 1):
        raise ValueError(f"{method} 小步长在此扫速无法组成有效的逐级采样窗，请降低扫速或使用整毫伏步长")
    count = scan_count(
        start,
        lo,
        hi,
        legs,
        up,
        step,
        origin_v=origin_v,
        end=end,
        centered_end_v=centered_end_v,
        mode=mode,
    )
    words = [0] * 37
    words[:3] = [levels.first, levels.high, levels.low]
    words[7] = relay
    words[8] = int(code == 12)
    words[9:12] = [clock, prescale, factor or 0]
    words[15:17] = [count & 0xFFFF, count >> 16]
    words[17:23] = [int(first * multiplier), int(span * multiplier), mode, quantum_steps, low, high]
    words[24:26] = [legs, int(up)]
    setup = levels.settings(_scan_input(speed, code, levels.first, automatic, relay))
    if auxiliary:
        words[34] = 2
        setup = (*setup[:17], (ocpt_run._packet(9, 1, 1), 5), *setup[17:])
        if automatic:
            setup += ((ocpt_run._packet(126, 0, 5), 100),)
    interval = sweep_increment(step, mode) / buffered_rate if buffered_rate else step / rate
    timing = Timing(single(interval), count, mode, clock, prescale, factor or 0, divisor, 0)
    a, bottom, top = (single(v / 1000) for v in (origin, *targets))
    unit = single(0.001 / multiplier)
    legacy = (
        int(single(top - a if up else a - bottom) / unit + 0.001),
        int((top - bottom) / unit + 0.001),
    )
    exact = tuple(words[17:19])
    if any(x - y not in (0, 1) for x, y in zip(exact, legacy)):
        raise ValueError("扫描长度无法与原厂采样窗口对齐")
    return Sweep(
        timing,
        tuple(setup),
        ocpt_run._packet(13, *words),
        _finish(),
        1 if direct else int(step * multiplier),
        legacy if legacy != exact else None,
        buffered_rate,
    )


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
    pair = tick.mode in (22, 24, 25)
    rows = IT_HISTORY_ROWS // 2 if pair else IT_HISTORY_ROWS
    if host_count == tick.count and tick.count < rows:
        return {}
    return dict(
        timedStorage=dict(
            hostRequestPoints=host_count,
            hostHistoryRows=rows,
            sampleBytes=2 * (tick.mode - 20) if pair else max(2, tick.mode),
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
    band = 0 if us < 30 else 7 + sum(us >= edge for edge in edges)
    if us < 1000:
        k = second = 1 if us < 10 else 2 if us < 100 else 3
    else:
        k = 3 if us < 9998 else 5 if us < 99978 else 6 if us < 999771 else 7
        second = 4 if us < 9998 else k if us < 9997701 else 8
    # The unscaled filter band determines the pre-connection settling wait
    # even when several bands select the same relay or filter setting.
    setup = list(step_input(k, dac, band, second, code))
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


def _paired_clock(us, count):
    """21.02 simultaneous current and external voltage, slot 26 modes 22/24/25."""
    if type(us) is not int or us > 50_000_000:
        raise ValueError("i-t 同步辅助输入要求整微秒周期，最长 50 s")
    if us <= 5_000:
        raise ValueError("i-t 同步辅助输入要求采样间隔大于 0.005 s")
    if us < 50_000 and us % 100:
        raise ValueError("i-t 同步辅助输入在 50 ms 以下需使用 0.1 ms 的整数倍，不能自动延长间隔")
    dt = single((us // 100) * single(0.0001)) if us < 50_000 else us / 1_000_000
    clock = timing(dt, 2 * us / 1_000_000, 0.001, IT_BUFFER_POINTS, 2e-6, 0.0002, 50)
    if clock.mode == 2:
        power = int(log2(clock.interval / 8e-6))
        clock = replace(clock, low=1 << power, high=power)
    if clock.mode not in (2, 4, 5) or clock.interval != single(dt):
        raise ValueError("同步辅助输入计时与指定周期不符")
    return replace(clock, count=count, mode=clock.mode + 20)


def timed_voltage_us(volts, us, count, code, *, ratio, auxiliary=False):
    """21.02 external i-t. Slots 3/4 must agree with all three words in slot 26."""
    if type(volts) not in (float, int) or not isfinite(volts) or abs(volts) > 10:
        raise ValueError("i-t 相对实际参比的电位范围为 ±10 V")
    paired = _paired_clock(us, count) if auxiliary else None
    base = _timed_us(0, us, count, code)
    if paired:
        base = replace(base, timing=paired)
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
    if auxiliary:
        # Slot 26 word 34 selects the external voltage input. It is not WE2.
        request = request[:72] + pack("<H", 2) + request[74:]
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


@dataclass(frozen=True, kw_only=True)
class OpenCircuit(Program):
    count_end: bool
    interval_factor: int = 1
    wrapped_count: int | None = None


def _ends_by_count(t, seconds):
    # 0x759625 exits only buffered modes at the received count. The
    # binary32 running clock at 0x759D04 may have sent ESC first. It is
    # independent of the final, evenly spaced time axis in the record.
    if t.mode not in (0, 1):
        return False
    clock = 0.0
    for _ in range(t.count):
        clock = single(clock + t.interval)
    return clock < single(seconds)


def open_clock(interval, seconds):
    """The initial filter clock and the final timer can differ on OCPT."""
    if not 1e-6 <= interval <= 50 or not 0.001 <= seconds <= 500000:
        raise ValueError("开路电位间隔或记录时长不在原厂设置范围内")
    profile = clock_plan(interval, seconds, single(0.00199999) / 6, IT_BUFFER_POINTS, 2e-6, 0.0001, 50)
    us = round(profile.requested * 1e6)
    if interval < 0.01 and abs(interval * 1e6 - us) > 1e-7:
        raise ValueError(
            "原厂会调整此开路采样间隔。10、100、1000 µs 以内分别按 1、5、50 µs 步进，1–10 ms 按 0.1 ms 步进"
        )
    if not 2 <= profile.timer.count <= 0xFFFFFFFF:
        raise ValueError("开路电位至少需要两个完整采样间隔")
    return profile


def open_circuit(interval, seconds, *, policy="exact"):
    """Open circuit is a voltage input. Neither alert bounds nor area drive the DAC."""
    if policy not in ("exact", "native"):
        raise ValueError("请核对采样间隔策略")
    profile = open_clock(interval, seconds)
    if profile.multiplier > 1 and policy != "native":
        actual = round(interval * profile.multiplier * 1e6)
        raise ValueError(f"开路仪器缓存超过 262120 点。请调整时长或明确选择原厂倍增后按 {actual} µs 采样")
    t = profile.timer
    if t.mode == 0:
        t = replace(t, low=1, high=0)
    # The host sends these settings before sizing slot 26, even when
    # doubling crosses a filter boundary or leaves buffered acquisition.
    us = round(profile.requested * 1e6)
    band = sum(profile.requested >= edge for edge in OCP_FILTERS)
    if us < 1000:
        pole = 1 if us < 10 else 2 if us < 100 else 3
        setup = ocpt_run.filter_setup(pole, pole, band=0 if us < 10 else 6)
    else:
        setup = ocpt_run.filter_setup((3, 5, 6, 7, 7)[band], 4 + band)
    return OpenCircuit(
        t,
        setup,
        ocpt_run._series(t),
        ocpt_run.finish(),
        count_end=_ends_by_count(t, seconds),
        interval_factor=profile.multiplier,
        wrapped_count=profile.wrapped_count,
    )
