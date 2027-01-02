"""Compare OCPT host-side timing fields with a delimited recording, offline.

The caller supplies object fields, including the instrument-specific timing
constants. No default calibration, serial I/O or packet construction.
"""

from dataclasses import dataclass

from .decoders.adc import single
from .requests import open_circuit_fields


@dataclass(frozen=True)
class Timing:
    interval: float
    count: int
    mode: int
    reload: int
    prescale: int
    factor: int | None
    low: int | None
    high: int | None

    def mismatches(self, request):
        info = open_circuit_fields(request, method="OCPT")
        words = request.words
        actual = dict(
            count=info.count_field,
            mode=info.mode,
            reload=words[9],
            prescale=words[10],
            factor=words[11] + 65536 * words[12],
            low=words[21],
            high=words[22],
        )
        # Unwritten fields can contain stale state from the previous run.
        return tuple(
            k for k, v in actual.items() if getattr(self, k) is not None and getattr(self, k) != v
        )


def _clock(dt):
    ticks = single(dt * 1e8 + single(0.001))
    if ticks < 65536:
        return 65536 - int(ticks), 0, None
    if ticks < 786432:
        return 65536 - int(ticks / 12), 1, None
    factor = int(ticks / 65536) + 1
    if factor < 65536:
        return 65536 - int(ticks) // factor, 2, factor
    ticks = single(ticks / 12)
    factor = int(ticks / 65536) + 1
    return 65536 - int(ticks) // factor, 3, factor


def _round_interval(dt):
    dt = max(single(1e-6), dt)
    for lower, upper, step in (
        (0, 1e-5, 1e-6),
        (1e-5, 1e-4, 5e-6),
        (1e-4, 0.001, 5e-5),
        (0.001, 0.01, 0.0001),
    ):
        if lower <= dt < upper:
            ratio = single(dt / single(step))
            units = int(ratio + single(1e-6))
            dt = single((units + int(ratio - units > 0.001)) * single(step))
    return dt


@dataclass(frozen=True)
class ClockPlan:
    requested: float
    multiplier: int
    timer: Timing
    wrapped_count: int | None


def timing(dt, seconds, threshold, capacity, adc_tick, overhead, hz):
    return clock_plan(dt, seconds, threshold, capacity, adc_tick, overhead, hz).timer


def clock_plan(dt, seconds, threshold, capacity, adc_tick, overhead, hz):
    """Select the initial grid once, then double without reapplying it."""
    if (
        type(hz) is not int
        or hz not in (50, 60)
        or type(capacity) is not int
        or not 1 <= capacity <= 0xFFFFFFFF
    ):
        raise ValueError("请核对工频和容量")
    if (
        any(type(x) not in (int, float) or not 1e-12 <= x <= 400 for x in (dt, threshold, adc_tick))
        or type(seconds) not in (int, float)
        or not 1e-12 <= seconds <= 500000
        or type(overhead) not in (int, float)
        or not 0 <= overhead <= 1
    ):
        raise ValueError("缺少有效的计时字段")
    requested = dt = _round_interval(single(dt))
    multiplier, wrapped = 1, None
    seconds, threshold, tick, overhead = map(single, (seconds, threshold, adc_tick, overhead))
    count = int(seconds / dt + single(0.01))
    if dt < threshold:
        # 75911D only tests the threshold on entry to this loop. 759144
        # compares the low 32 bits. Preserve evidence of premature host
        # exit, while sizing the actual request from the full duration.
        while count > capacity:
            if wrapped is None and count > 0xFFFFFFFF and (count & 0xFFFFFFFF) <= capacity:
                wrapped = count & 0xFFFFFFFF
            multiplier *= 2
            dt = single(dt * 2)
            count = int(seconds / dt + single(0.01))
    if not count or dt > 400:
        raise ValueError("缺少完整采样间隔")
    timer = _mode(dt, count, threshold, tick, overhead, hz)
    return ClockPlan(requested, multiplier, timer, wrapped)


def _mode(dt, count, threshold, tick, overhead, hz):
    clock = _clock(dt)
    if dt < 8e-6:
        return Timing(dt, count, 0, *clock, None, None)
    if dt < threshold or dt < 0.01:
        mode = 1 if dt < threshold else 2
        span = single(dt - single(4e-6)) if mode == 1 else single((dt - 2 * overhead) / 2)
        limit = single(span / tick + single(0.0001))
        power = max(k for k in range(16) if k == 0 or (1 << k) <= limit)
        return Timing(dt, count, mode, *clock, 1 << power, power)

    period = single(0.02 if hz == 50 else 0.0166667)

    def accumulation(width):
        cycles = single((dt - width * overhead) / period)
        if cycles > 1:
            cycles = int(cycles + single(0.01))
        return single(single(cycles * period) / tick)

    units = accumulation(4)
    mode = 4
    if units > 65536:
        units = min(16777216, accumulation(5))
        mode = 5
    if units < 1:
        raise ValueError("计时常数与累积除数不匹配")
    return Timing(dt, count, mode, *clock, int(units) % 65536, int(units) // 65536)


@dataclass(frozen=True)
class Audit:
    failures: tuple[int, ...]
    missing: tuple[int, ...]
    exit_variant: str

    @property
    def complete(self):
        """A complete host transcript is still not proof of output state."""
        return not self.failures and not self.missing


def audit_cycle(records, *, omit_first_exit=False):
    """Check 21.02 OCPT call boundaries, not arbitrary byte stream splits.

    Each record is the observed (tx, rx) of one dispatcher invocation,
    including retries. A failed exchange remains a failure after recovery.
    """
    from .requests import inspect_request

    if type(omit_first_exit) is not bool:
        raise ValueError("需要明确退出分支")
    layout = [(48, ()), (93, (0,)), (94, (0,)), (95, (0,)), (92, (1,)), (91, (1,)), (26, None)]
    if not omit_first_exit:
        layout.append((1, ()))
    layout.append((47, ()))
    if len(records) > len(layout):
        raise ValueError("多余的通信记录")
    failures = []
    for index, ((slot, words), (tx, rx)) in enumerate(zip(layout, records), 1):
        try:
            request = inspect_request(tx, rx)
            if slot != request.slot or (words is not None and words != request.words):
                raise ValueError("不匹配的通信记录")
            if slot == 26:
                open_circuit_fields(request, method="OCPT")
                if request.words[23] != int(omit_first_exit):
                    raise ValueError("实验间连接标志与退出分支不一致")
        except ValueError:
            failures.append(index)
    return Audit(
        tuple(failures),
        tuple(range(len(records) + 1, len(layout) + 1)),
        "short" if omit_first_exit else "regular",
    )
