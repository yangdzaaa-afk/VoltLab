"""Bounded, fixed-range AC profiles for the internal resistor.

The sinusoid is generated here. Neither the UI nor the network can provide a
table, a device address, a phase increment, a gain or a control byte.
"""

import math
import struct

from ..decoders.adc import single
from ..ocpt import Timing
from ..ocpt_run import _packet
from . import dac
from .common import RANGE, Internal, _finish, _setup

WAVE_COUNTS = {"ACV": 500, "SHACV": 1000}
AVERAGES = {25: 3, 50: 7, 100: 15}
WAVE_QUERY = _packet(67)
PROFILE = _packet(63)
ZERO = _packet(11, 32768)


def alternating_check(method, width, frequency, up, *, ratio=1.0):
    if (
        type(method) is not str
        or method not in WAVE_COUNTS
        or type(width) is not int
        or width not in (10, 20)
        or type(frequency) is not int
        or frequency not in AVERAGES
        or type(up) is not bool
    ):
        raise ValueError("请核对内置电阻交流方法、电位范围、频率和方向")
    mv = -width if up else width
    first, fine = dac.bias(mv / 1000, ratio)
    n = WAVE_COUNTS[method]
    averages = AVERAGES[frequency]
    base = list(_setup(3, 32768, 4, pole=3))
    base[10] = (_packet(4, first), 2)
    setup = (
        *base[:17],
        (_packet(74, 5), 3),
        (WAVE_QUERY, 0),
        *base[17:],
        (PROFILE, 0),
        (_packet(120, 4), 5),
        (_packet(117, 3), 115),
    )
    args = [0] * 37
    args[:5] = [32768, first, fine, *dac.increment(0.002 if up else -0.002, ratio)]
    args[7] = RANGE
    args[9] = 65536 - 100_000_000 // (frequency * n)
    # The 2 mV step over [-width, width] produces exactly width points.
    args[15] = width
    args[17:19] = [n, averages * n // 5]
    args[21] = 1
    args[23:26] = [1, averages, int(up)]
    args[29:36] = [125, 250, 375, 500, 517, 1, n // 5]
    t = Timing(single(0.2), width, 0, args[9], 0, 0, averages, 0)
    return Internal(
        method,
        mv,
        0.2,
        width,
        t,
        setup,
        _packet(24, *args),
        ((ZERO, 2), *_finish()),
        width=width,
        period_ms=200,
        frequency=frequency,
        up=up,
        phase_count=n // 5,
    )


def calibrated(plan, ratio):
    return alternating_check(plan.method, plan.width, plan.frequency, plan.up, ratio=ratio)


def verification(plan, ratio):
    return dict(ratio=ratio, dc=list(struct.unpack_from("<4H", plan.request, 6)))


def identifier(plan):
    return WAVE_COUNTS[plan.method] + (50 if plan.up else -50)


def tables(plan):
    n = WAVE_COUNTS[plan.method]
    key = identifier(plan)
    amp = single(0.005 if plan.up else -0.005)
    unit = single(0.01 / 32768)
    pi = single(math.pi)
    words = tuple(
        int(single(single(math.sin(single(j / n * 2 * pi))) * amp) / unit + 32768.001)
        for j in range(n + 100)
    )
    if min(words) != 16384 or max(words) != 49152:
        raise ValueError("交流波形表幅度异常")
    return (
        (_packet(23, n + 100, 0, key), struct.pack(f"<{n + 100}H", *words)),
        (_packet(23, 4, 32766, key), struct.pack("<4H", *([32768] * 4))),
    )


def prepare(link, plan):
    current = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
    info = link.trace["wave"] = dict(previous=current, selected=identifier(plan), replies=[])
    if current != identifier(plan):
        for packet, data in tables(plan):
            reply = link.request(packet, table=data, size=1, timeout=1.0)
            info["replies"].append(reply[0])
        # The legacy host ignores the reply values. Check the resulting
        # identifier before measuring rather than interpreting a status byte.
        after = int.from_bytes(link.request(WAVE_QUERY, size=2), "little")
        info["verified"] = after
        if after != identifier(plan):
            raise IOError("交流波形编号未更新，已取消测量")


def coordinates(plan):
    start = single(plan.mv / 1000)
    delta = single(0.002 if plan.up else -0.002)
    for j in range(1, plan.count + 1):
        value = single(start + j * delta)
        if j == plan.count:
            value = min(value, -start) if plan.up else max(value, -start)
        yield value
