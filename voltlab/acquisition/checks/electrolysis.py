"""Offline BE model. This is deliberately not an Internal instrument plan.

The 21.02 BE entry sends the same bytes for both states of the internal
dummy switch. No inference about physical routing is made from slot 27.
The limited model here has no pre-electrolysis, ratio stop or hold.
"""

from dataclasses import dataclass

from ..decoders.adc import single
from ..decoders.pulse_adc import Pulse
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from .common import RANGE, SENSITIVITY, _finish, _setup
from .dac import bias

INTERVALS = (0.1, 0.125, 0.2, 0.25, 0.5, 1.0, 2.0)
LEVELS = (-10, -5, 0, 5, 10)


@dataclass(frozen=True)
class Electrolysis:
    mv: int
    interval: float
    count: int
    automatic: bool
    timing: Timing
    setup: tuple
    request: bytes
    finish: tuple
    method = "BE"
    sensitivity = SENSITIVITY
    range_code = RANGE

    def channel(self, coeff):
        t = self.timing
        return Pulse(
            method=self.method,
            mode=t.mode,
            length=self.count,
            full_scale=10.0,
            adc_zero=coeff["zero"],
            adc_gain=coeff["gain"],
            overflow_at=single(10 * single(0.98)),
            interval=t.interval,
            positive="anodic",
            fixed_code=None if self.automatic else RANGE,
            divider=t.low + 65536 * t.high,
        )

    def times(self):
        return (single((i + 1) * self.timing.interval) for i in range(self.count))


def validate(mv, interval, points, *, automatic=False):
    if (
        type(mv) is not int
        or mv not in LEVELS
        or type(interval) not in (int, float)
        or interval not in INTERVALS
        or type(automatic) is not bool
    ):
        raise ValueError("请核对 BE 离线对照的电位、量程模式与采样间隔")
    if type(points) is not int or not 2 <= points <= 300 or interval * points > 30:
        raise ValueError("BE 离线对照需 2 至 300 点，时长不超过 30 秒")


def build(mv, interval, points, *, automatic=False, ratio=1.0):
    validate(mv, interval, points, automatic=automatic)
    hi, lo = bias(mv / 1000, ratio)
    dt = single(interval)
    mode = 4 if interval <= 0.125 else 5
    # Auto-ranging reserves 5 ms. Fixed range reserves 100 µs per ADC byte.
    divider = int(interval * 500000) - (2500 if automatic else 50 * mode)
    high, low = divmod(divider, 65536)
    reload, prescale, factor = _clock(dt)
    timing = Timing(dt, points, mode, reload, prescale, factor, low, high)
    args = [0] * 37
    args[:3] = [32768, hi, lo]
    args[7] = 3 if automatic else RANGE
    args[9:12] = [reload, prescale, factor]
    args[15] = 1
    args[17:23] = [1, 1, mode, 1, low, high]
    args[24:26] = [2, int(mv < 0)]
    args[30] = int(automatic)
    if automatic:
        init = list(_setup(3, 32768 + 10 * mv, 0)[:17])
        init[2] = (_packet(0, 3), 18)
        init[6] = (_packet(145, 1), 0)
        before = after = (init[2], init[3])
    else:
        init = _setup(6 if interval < 1 else 7, 32768 + 10 * mv, 6)[:17]
        before = ((_packet(0, RANGE), 18),)
        after = ((_packet(6, 5, 4 if interval < 0.5 else 5, 3 if interval < 1 else 5), 100),)
    setup = (
        *init,
        *before,
        (_packet(6, 0, 0, 0), 100),
        (_packet(3, 32768), 2),
        (_packet(4, hi), 2),
        *after,
    )
    # This entry streams a single-point request until a host-side stop.
    return Electrolysis(
        mv, interval, points, automatic, timing, setup, _packet(27, *args), ((_packet(1), 17), *_finish())
    )


def calibrated(plan, ratio):
    return build(plan.mv, plan.interval, plan.count, automatic=plan.automatic, ratio=ratio)
