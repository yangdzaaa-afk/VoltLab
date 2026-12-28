"""Verified zero-start, fixed-potential sequences for the internal resistor.

Each ADC integral occupies five bytes. The device produces cycles until the
host stops it. No potential ramp or second electrode is requested.
"""

from ..decoders.adc import single
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from .common import Internal, _finish, _setup

# Indices of the measured phases, zero based. The other phases settle for
# the full programmed duration. The 50 Hz profile integrates for one third of
# each measured phase in this branch.
MEASURED = {"DPA": (1, 2), "DDPA": (1, 2, 4, 5), "TPA": (2,)}
SLOTS = {"DPA": 69, "DDPA": 70, "TPA": 71}
WIDTHS = (5, 10)
HOLD_MS = (50, 100, 200)
REPEATS = (5, 10, 20)


def levels(method, width, up):
    first = width if up else -width
    return (0, first, -first) + ((0, -first, first) if method == "DDPA" else ())


def cycle_check(method, width, phase_ms, cycles, up):
    if (
        type(method) is not str
        or method not in MEASURED
        or type(width) is not int
        or width not in WIDTHS
        or type(phase_ms) is not int
        or phase_ms not in HOLD_MS
        or type(cycles) is not int
        or cycles not in REPEATS
        or type(up) is not bool
    ):
        raise ValueError("请核对内置电阻计时脉冲的幅度、每步时长、循环次数与方向")
    values = levels(method, width, up)
    duration = single(phase_ms / 1000)
    period = phase_ms * len(values)
    plain = _clock(duration)
    measured = _clock(single(duration / 3))
    divider = phase_ms * 500 // 3
    args = [0] * 56
    for j, mv in enumerate(values):
        capture = j in MEASURED[method]
        args[j] = 32768 + 10 * mv
        pos = 9 + j * 4
        args[pos : pos + 3] = measured if capture else plain
        args[33 + 2 * j] = divider if capture else 1
    setup = _setup(5, 32768, 6)
    return Internal(
        method,
        0,
        period / 1000,
        cycles,
        Timing(single(period / 1000), cycles, 0, *plain, 1, 0),
        (*setup[:17], *setup[9:11], *setup[17:]),
        _packet(SLOTS[method], *args),
        _finish(),
        width=width,
        up=up,
        hold_ms=phase_ms,
        period_ms=period,
        divisors=(divider,) * len(MEASURED[method]),
    )


def coordinates(plan):
    elapsed = 0.0
    for _ in range(plan.count):
        # The host stores float32 time after every addition.
        elapsed = single(elapsed + plan.timing.interval)
        yield elapsed
