"""Verified low-level pulse profiles for the 660E internal resistor only."""

from ..decoders.adc import single
from ..ocpt import Timing, _clock
from ..requests import packet as _packet
from .common import PERIODS as PERIODS
from .common import RANGE, Internal, _finish, _setup

LIMITS = (10, 15)
# Preserve the original sign and one's-complement words exactly. Positive and
# negative sweeps do not use the same two's-complement operation.
FIELDS = {
    "NPV": ((0, 10, 0, 10), (65535, 65525, 65535, 65525)),
    "DPV": ((0, 65496, 0, 50), (65535, 39, 65535, 65485)),
    "SWV": ((0, 65446, 0, 100), (65535, 89, 65535, 65435)),
}


def clock(seconds):
    reload, prescale, factor = _clock(single(seconds))
    return [reload, prescale, factor or 0]


def pulse_check(method, width, period_ms, up):
    if (
        type(method) is not str
        or method not in PERIODS
        or type(width) is not int
        or width not in LIMITS
        or type(period_ms) is not int
        or period_ms not in PERIODS[method]
        or type(up) is not bool
    ):
        raise ValueError("请核对内置电阻脉冲方法、电位范围、周期和方向")
    period = period_ms / 1000
    sign = 1 if up else -1
    mv = -sign * width
    dac = 32768 + 10 * mv
    count = 2 * width
    k, band, second = (3, 5, 4) if method == "SWV" and period_ms <= 100 else (5, 6, 5)
    setup = _setup(k, dac, band, second_filter=second)
    args = [0] * 37
    args[0:2] = [dac, 32768]
    divider = 8350
    if method == "DNPV":
        # Two 50 ms pulses. The request does not contain the point count.
        # Acquisition is ended by the host, including on normal completion.
        slot = 72
        setup = (*setup[:17], *setup[9:11], *setup[17:])
        args[:6] = [dac, dac, dac + 50 * sign, *FIELDS["NPV"][int(not up)][:2], RANGE]
        clk = clock(period - 0.1)
        args[8:11] = clk
        args[12:15] = args[16:19] = clock(0.05 - 0.0167)
        args[20:23] = clock(0.0167)
        args[24] = divider
    else:
        args[17:20] = [1, 1, 4]
        args[24:26] = [1, int(up)]
        if method == "SWV":
            slot = 22
            args[0] -= 40 * sign
            args[3:7] = FIELDS[method][int(not up)]
            args[7] = RANGE
            clk = clock(period / 2)
            args[9:12] = clk
            args[15] = count
            divider = period_ms * 125
        else:
            slot = 19
            if method == "DPV":
                args[0] += 10 * sign
            args[2:6] = FIELDS[method][int(not up)]
            args[6] = RANGE
            clk = clock(period - 0.05)
            args[8:11] = clk
            args[12:15] = clock(0.05)
            args[16] = count
            args[20] = int(method == "NPV")
        args[21] = divider
    t = Timing(single(period), count, 4, *clk, divider, 0)
    return Internal(
        method,
        mv,
        period,
        count,
        t,
        setup,
        _packet(slot, *args),
        _finish(),
        width=width,
        up=up,
        period_ms=period_ms,
    )


def coordinates(plan):
    pos = single(plan.mv / 1000)
    end = -pos
    delta = single(0.001 if plan.up else -0.001)
    for j in range(1, plan.count + 1):
        value = single(pos + j * delta)
        if j == plan.count:
            value = min(value, end) if plan.up else max(value, end)
        yield value
