"""Bounded external CV/LSV native 1 mV scan encoder.

The original small-scan request encodes the starting DAC word, first leg
length, full span, total samples and number of legs independently. Never
extend a measured axis by an extra boundary point.
"""

from dataclasses import dataclass

from ..decoders.adc import single, sweep
from . import native_adc, we1_range
from .common import RANGE

PROFILE_KEYS = {"start_mv", "low_mv", "high_mv", "legs", "rate"}
RATES = {"CV": (20, 50, 100), "LSV": (10, 20, 50, 100)}


def extended(profile):
    return type(profile) is dict and profile.keys() in (PROFILE_KEYS, PROFILE_KEYS | {"range_code"})


@dataclass(frozen=True)
class Scan(we1_range.Ranged):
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
    code = profile.get("range_code", RANGE)
    # The native internal 20 mV standard scan is already encoded and
    # independently replayed. Only its exact symmetric shape qualifies
    # for the next passive WE1 diagnostic (not arbitrary wider limits).
    wider = (lo, hi) == (-20, 20) and (
        method == "CV" and start == 0 and legs == 2 and rate in (50, 100)
        or method == "LSV" and start == (-20 if up else 20) and legs == 1 and rate in (20, 50, 100)
    )
    if (
        (
            code not in we1_range.CODES or not -we1_range.PEAK_MV <= lo <= start <= hi <= we1_range.PEAK_MV
            or count > 4000
            if "range_code" in profile
            else not (-10 <= lo <= start <= hi <= 10 or wider) or count > 100 or count > 2 * rate
        )
        or span <= 10  # smaller/equal spans failed the native input branch
        or first < 1
        or not 1 <= legs <= (4000 if "range_code" in profile else 4)
        or (not 1<=rate<=200 if "range_code" in profile else rate not in RATES[method])
        or method == "LSV" and (legs != 1 or first != span)
    ):
        raise ValueError("WE1 扫描需跨度大于 10 mV、1 mV 采样。100 µA/V 仅限原低幅方案，1 或 10 mA/V 支持整数 1–200 mV/s、最多 4000 点，LSV 为单向整跨度")
    period = 1 / rate
    encoded = native_adc.sweep(method, start, lo, hi, legs, up, rate, 1, code)
    return Scan(
        method, start, period, count, encoded.timing,
        encoded.setup, encoded.request, encoded.finish, width=span, rate=rate, up=up, segments=legs,
        low_mv=lo, high_mv=hi, range_code=code, sensitivity=single(10.0**-code),
    )


def post_stop_fragment(trace, plan, spec):
    """Prove bytes were pending only between the two ESC writes.

    Never consume them as samples, trim the tail or infer a missing word.
    An unread byte at completion, an entire extra ADC word, a missing
    boundary, or any non-ordinary exit still requires review.
    """
    from .. import trailer

    if not isinstance(plan, Scan) or not we1_range.active(plan):
        return False
    series=trace["series"]
    stop=trace["stop"]
    receipt=trailer.inspect(stop)
    n=receipt.excess
    return (trace["firmware"]["version"]=="22.02" and trace.get("exit_sequence")=="sent"
            and spec.size==4 and series["received"]==len(series["readings"])==spec.length==plan.count
            and not series.get("partial_hex") and not receipt.interrupted
            and stop.get("format")==1 and stop.get("sent")==2 and 0<n<spec.size
            and stop.get("before_esc")==0 and stop.get("after_esc")==[n,n+len(trailer.MARKER)]
            and receipt.tail[n:]==trailer.MARKER and receipt.marker==len(trailer.MARKER)
            and 400<=stop.get("quiet_ms",0)<=3500
            and stop.get("replies") in (["55","aa"],["e0e0e0e0e055","aa"]))
