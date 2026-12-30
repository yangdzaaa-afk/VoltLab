"""Bounded external CV/LSV native 1 mV ADC increments and grouped sample windows.

The original small-scan request encodes the starting DAC word, first leg
length, full span, total samples and number of legs independently. Never
extend a measured axis by an extra boundary point.
"""

from dataclasses import dataclass, replace

from ..decoders.adc import single, sweep
from . import native_adc, we1_range
from .common import RANGE

PROFILE_KEYS = {"start_mv", "low_mv", "high_mv", "legs", "rate"}
RATES = {"CV": (20, 50, 100), "LSV": (10, 20, 50, 100)}


def extended(profile):
    return type(profile) is dict and profile.keys() in (
        PROFILE_KEYS,
        PROFILE_KEYS | {"range_code"},
        PROFILE_KEYS | {"range_code", "step_mv"},
        PROFILE_KEYS | {"range_code", "auto"},
        PROFILE_KEYS | {"range_code", "step_mv", "auto"},
    )


@dataclass(frozen=True)
class Scan(we1_range.Ranged):
    low_mv: int = -10
    high_mv: int = 10
    step_mv: int = 1

    @property
    def scan_step(self):
        # 21.02 stores a binary32 1 mV increment before multiplying by
        # the number of reads. At 10 mV this changes the first X by 1 mV.
        return super().scan_step if self.step_mv == 1 else single(single(0.001) * self.step_mv)

    def channel(self, coeff):
        channel = super().channel(coeff)
        return channel if self.step_mv == 1 else replace(channel, reads=self.step_mv)

    @property
    def first(self):
        return self.high_mv - self.mv if self.up else self.mv - self.low_mv

    def coordinates(self, spec):
        return sweep(spec, self.mv / 1000, self.low_mv / 1000, self.high_mv / 1000, self.up)

    def segment(self, index):
        if type(index) is not int or not 0 <= index < self.count:
            raise ValueError("扫描原始点号不在计划内")
        start = index * self.step_mv
        return 1 if start < self.first else 2 + (start - self.first) // (self.high_mv - self.low_mv)


def build(method, profile, *, up):
    if (
        type(method) is not str
        or method not in RATES
        or type(up) is not bool
        or not extended(profile)
        or any(type(v) is not int for v in profile.values())
    ):
        raise ValueError("WE1 扫描方案字段无效")
    start, lo, hi, legs, rate = (profile[k] for k in ("start_mv", "low_mv", "high_mv", "legs", "rate"))
    span = hi - lo
    first = hi - start if up else start - lo
    step = profile.get("step_mv", 1)
    if "step_mv" in profile and (not 2 <= step <= 20 or first % step or span % step):
        raise ValueError("每段须覆盖完整的采样窗，WE1 当前已核对 1–20 mV 整数步长")
    count = (first + span * (legs - 1)) // step
    code = profile.get("range_code", RANGE)
    automatic = "auto" in profile
    if automatic and (profile["auto"] != 1 or (rate <= 10 and code != 3)):
        raise ValueError("自动量程启动档与原厂要求不符")
    # The native internal 20 mV standard scan is already encoded and
    # independently replayed. Only its exact symmetric shape qualifies
    # for the next passive WE1 diagnostic (not arbitrary wider limits).
    wider = (lo, hi) == (-20, 20) and (
        method == "CV"
        and start == 0
        and legs == 2
        and rate in (50, 100)
        or method == "LSV"
        and start == (-20 if up else 20)
        and legs == 1
        and rate in (20, 50, 100)
    )
    if (
        (
            code not in we1_range.CODES
            or not -we1_range.PEAK_MV <= lo <= start <= hi <= we1_range.PEAK_MV
            or count > native_adc.MAX_SCAN_POINTS
            if "range_code" in profile
            else not (-10 <= lo <= start <= hi <= 10 or wider) or count > 100 or count > 2 * rate
        )
        or span <= 10  # smaller/equal spans failed the native input branch
        or first < 1
        or not 1 <= legs <= (65535 if "range_code" in profile else 4)
        or (not 1 <= rate <= 200 if "range_code" in profile else rate not in RATES[method])
        or method == "LSV"
        and (legs != 1 or first != span)
    ):
        raise ValueError(
            "WE1 扫描需跨度大于 10 mV、完整采样窗。100 µA/V 仅限原低幅方案，1 或 10 mA/V 支持整数 1–200 mV/s、最多 256000 点，须与原厂计数一致，LSV 为单向整跨度"
        )
    period = step / rate
    encoded = native_adc.sweep(method, start, lo, hi, legs, up, rate, step, code, automatic=automatic)
    return Scan(
        method,
        start,
        period,
        count,
        encoded.timing,
        encoded.setup,
        encoded.request,
        encoded.finish,
        width=span,
        rate=rate,
        up=up,
        segments=legs,
        low_mv=lo,
        high_mv=hi,
        step_mv=step,
        range_code=code,
        sensitivity=single(10.0**-code),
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
    series = trace["series"]
    stop = trace["stop"]
    receipt = trailer.inspect(stop)
    n = receipt.excess
    # The physical boundary is one ADC conversion even if several of
    # them are averaged into each plotted point. Never allow a full word.
    width = 3 if spec.mode == 14 else 4
    if spec.reads != plan.step_mv or spec.mode not in (4, 14) or spec.size != width * spec.reads:
        return False
    if spec.mode == 14:
        # 22.02: a single repeated range tag pending between ESC writes.
        # It cannot be decoded as a conversion. Reject a different tag,
        # a split value, or any complete extra conversion.
        if n != 1 or not receipt.tail or not series["readings"]:
            return False
        last = bytes.fromhex(series["readings"][-1]["raw_hex"])
        if len(last) != spec.size or not 0 <= last[-3] <= 12 or last[-3] != receipt.tail[0]:
            return False
    return (
        trace["firmware"]["version"] == "22.02"
        and trace.get("exit_sequence") == "sent"
        and series["received"] == len(series["readings"]) == spec.length == plan.count
        and not series.get("partial_hex")
        and "window_prefix_hex" not in series
        and not receipt.interrupted
        and stop.get("format") == 1
        and stop.get("sent") == 2
        and 0 < n < width
        and stop.get("before_esc") == 0
        and stop.get("after_esc") == [n, n + len(trailer.MARKER)]
        and receipt.tail[n:] == trailer.MARKER
        and receipt.marker == len(trailer.MARKER)
        and 400 <= stop.get("quiet_ms", 0) <= 3500
        and stop.get("replies") in (["55", "aa"], ["e0e0e0e0e055", "aa"])
    )
