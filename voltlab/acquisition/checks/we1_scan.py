"""Bounded external CV/LSV low-amplitude native 1 mV scan encoder.

The original small-scan request encodes the starting DAC word, first leg
length, full span, total samples and number of legs independently. Never
extend a measured axis by an extra boundary point.
"""

from dataclasses import dataclass

from ..decoders.adc import single, sweep
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from .common import RANGE, Internal, _finish, _setup

PROFILE_KEYS = {"start_mv", "low_mv", "high_mv", "legs", "rate"}
RATES = {"CV": (20, 50, 100), "LSV": (10, 20, 50, 100)}


def extended(profile):
    return type(profile) is dict and profile.keys() == PROFILE_KEYS


@dataclass(frozen=True)
class Scan(Internal):
    low_mv: int = -10
    high_mv: int = 10

    @property
    def first(self):
        return self.high_mv - self.mv if self.up else self.mv - self.low_mv

    def coordinates(self, spec):
        return sweep(spec, self.mv / 1000, self.low_mv / 1000, self.high_mv / 1000, self.up)

    def segment(self, index):
        if type(index) is not int or not 0 <= index < self.count:
            raise ValueError("扫描原始点号不在计划内")
        return 1 if index < self.first else 2 + (index - self.first) // (self.high_mv - self.low_mv)


def build(method, profile, *, up):
    if (
        type(method) is not str or method not in RATES or type(up) is not bool
        or not extended(profile) or any(type(v) is not int for v in profile.values())
    ):
        raise ValueError("WE1 扫描方案字段无效")
    start, lo, hi, legs, rate = (profile[k] for k in ("start_mv", "low_mv", "high_mv", "legs", "rate"))
    span = hi - lo
    first = hi - start if up else start - lo
    count = first + span * (legs - 1)
    # The native internal 20 mV standard scan is already encoded and
    # independently replayed. Only its exact symmetric shape qualifies
    # for the next passive WE1 diagnostic (not arbitrary wider limits).
    wider = (lo, hi) == (-20, 20) and (
        method == "CV" and start == 0 and legs == 2 and rate in (50, 100)
        or method == "LSV" and start == (-20 if up else 20) and legs == 1 and rate in (20, 50, 100)
    )
    if (
        not (-10 <= lo <= start <= hi <= 10 or wider)
        or span <= 10  # smaller/equal spans failed the native input branch
        or first < 1
        or not 1 <= legs <= 4
        or rate not in RATES[method]
        or count > 100 or count > 2 * rate
        or method == "LSV" and (legs != 1 or first != span)
    ):
        raise ValueError("WE1 扫描限原始 ±10 mV、跨度大于10 mV、1 mV采样、最多4段和2秒；另有固定对称 ±20 mV 的 CV/LSV 无源台架待验方案，LSV为单向整跨度")
    period = 1 / rate
    reload, prescale, factor = _clock(single(period / 10))
    dac = 32768 + 10 * start
    args = [0] * 37
    args[0], args[1], args[7] = dac, 32768, RANGE
    args[9:12] = [reload, prescale, factor or 0]
    args[15] = count
    args[17:22] = [first, span, 4, 10, 50000 // rate]
    args[24:26] = [legs, int(up)]
    timing = Timing(single(period), count, 4, reload, prescale, factor or 0, 10 * args[21], 0)
    return Scan(
        method, start, period, count, timing,
        _setup(5 if rate == 100 else 6, dac, 6, 6 if rate == 10 else 5),
        _packet(13, *args), _finish(), width=span, rate=rate, up=up, segments=legs,
        low_mv=lo, high_mv=hi,
    )
