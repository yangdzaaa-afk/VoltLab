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
from .be_history import clock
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
    return continuous(mv, round(interval * 1000), points, automatic=automatic, ratio=ratio)


def validate_clock(mv, ms):
    if type(mv) is not int or not -3276 <= mv <= 3276 or type(ms) is not int or not 100 <= ms <= 100000:
        raise ValueError("BE 单点流需可编码的整毫伏电位、100–100000 ms 间隔")


def _primary(mv, ms, *, automatic, ratio):
    validate_clock(mv, ms)
    if type(automatic) is not bool:
        raise ValueError("BE 量程模式无效")
    interval = ms / 1000
    hi, lo = bias(mv / 1000, ratio)
    c = clock(interval, automatic=automatic)
    dt, mode = c.interval, c.width
    high, low = divmod(c.divider, 65536)
    reload, prescale, factor = _clock(dt)
    args = [0] * 37
    args[:3] = [32768, hi, lo]
    args[7] = 3 if automatic else RANGE
    args[9:12] = [reload, prescale, factor]
    args[15] = 1
    args[17:23] = [1, 1, mode, 1, low, high]
    args[24:26] = [2, int(mv < 0)]
    args[30] = int(automatic)
    return hi, (dt, mode, reload, prescale, factor, low, high), _packet(27, *args)


def stream_request(mv, ms, *, ratio, automatic=False):
    """The BE primary contains no point or elapsed-time limit."""
    return _primary(mv, ms, automatic=automatic, ratio=ratio)[2]


def continuous(mv, ms, budget, *, ratio, automatic=False):
    """Compile an ungrouped BE stream. Budget is a host bound, never a firmware endpoint."""
    if type(budget) is not int or not 2 <= budget <= 5_000_000:
        raise ValueError("BE 主机接收保护点数无效")
    hi, fields, packet = _primary(mv, ms, automatic=automatic, ratio=ratio)
    timing = Timing(fields[0], budget, *fields[1:])
    interval = ms / 1000
    if automatic:
        init = list(_setup(3, 32768 + 10 * mv, 0)[:17])
        init[2] = (_packet(0, 3), 18)
        init[6] = (_packet(145, 1), 0)
        before = after = (init[2], init[3])
    else:
        # 21.02 slot 126 and the final slot 6 do not share all filter
        # boundaries. These are the first matching integer milliseconds.
        second = 6 if ms < 1000 else 7 if ms < 9998 else 8
        bandwidth = 4 if ms < 300 else 5 if ms < 3000 else 6
        pole = 3 if ms < 1000 else 5 if ms < 9998 else 6 if ms < 99978 else 7
        init = _setup(6 if ms < 1000 else 7, 32768 + 10 * mv, 6, second_filter=second)[:17]
        before = ((_packet(0, RANGE), 18),)
        after = ((_packet(6, 5, bandwidth, pole), 100),)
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
        mv, interval, budget, automatic, timing, setup, packet, ((_packet(1), 17), *_finish())
    )


def calibrated(plan, ratio):
    ms = round(plan.interval * 1000)
    if ms / 1000 != plan.interval:
        raise ValueError("BE 时钟无法无损映射")
    return continuous(plan.mv, ms, plan.count, automatic=plan.automatic, ratio=ratio)
