"""Bounded i-t WE1 variable plan and original signed charge endpoint.

Original 21.02 ADC integrates I*dt, not |I|*dt. Its macro abortq compares
the absolute accumulated charge with a non-negative limit, inclusive.
"""

from ..decoders.adc import single
from . import native_adc, we1_range
from .common import RANGE, Internal

INTERVALS_MS = native_adc.TIMED_MS
# Retain the original low-amplitude envelope and fixed current guard.
# The timed DAC encodes every integer mV; the five legacy settings
# were bench replay examples, not a discrete DAC or timer restriction.
MAX_LEGACY_MV = 10
PROFILE_KEYS = {"ms", "count", "mv", "charge_pc"}
CHARGE_SCALE = 10**12
# Use the observed uncompressed 21.02 display domain. Above this the
# vendor combines rows. Neither field is a hardware counter limit.
# Duration and optional host cutoff use the experiment editor's domains.
MAX_COUNT = 256_000
MAX_DURATION_MS = 500_000 * 1000
LIMIT_CHARGE_PC = 100_000 * CHARGE_SCALE


def valid_interval(value):
    return (
        type(value) in (float, int)
        and 0 < value <= INTERVALS_MS[-1] / 1000
        and round(value * 1000) in INTERVALS_MS
        and value == round(value * 1000) / 1000
    )


def extended(profile):
    return type(profile) is dict and profile.keys() in (PROFILE_KEYS, PROFILE_KEYS | {"range_code"})


def has_charge(profile):
    return extended(profile) and bool(profile["charge_pc"])


def bounds(profile):
    if (
        not extended(profile)
        or any(type(v) is not int for v in profile.values())
        or (
            profile["range_code"] not in we1_range.CODES or abs(profile["mv"]) > we1_range.START_MV
            if "range_code" in profile
            else abs(profile["mv"]) > MAX_LEGACY_MV
        )
        or profile["ms"] not in INTERVALS_MS
        or not 2 <= profile["count"] <= MAX_COUNT
        or profile["count"] * profile["ms"] > MAX_DURATION_MS
        or not 0 <= profile["charge_pc"] <= LIMIT_CHARGE_PC
    ):
        raise ValueError(
            "i-t WE1 在 100 µA/V 支持 ±10 mV 内整数毫伏，1 或 10 mA/V 按负载校验，11–50000 ms 整数间隔，2–256000 点（原厂未合并数据区间），最长 500000 s，选填电量截止至 100000 C"
        )


def program(profile):
    """The timer word depends on interval alone for this fixed integration path."""
    bounds(profile)
    mv, count = profile["mv"], profile["count"]
    interval = profile["ms"] / 1000
    code = profile.get("range_code", RANGE)
    model = Internal if code == RANGE else we1_range.Ranged
    encoded = native_adc.timed(mv, profile["ms"], count, code)
    return model(
        "i-t",
        mv,
        interval,
        count,
        encoded.timing,
        encoded.setup,
        encoded.request,
        encoded.finish,
        range_code=code,
        sensitivity=single(10.0**-code),
    )


def receive_budget(interval, count):
    # Keep the existing 4 s timeout for short runs. Never use a long
    # plan's overall deadline as the timeout for a missing next sample.
    dt = round(interval, 6)
    duration = dt * count
    return (duration + dt) * 1.01 + 2.0 if duration > 2 else 4.0


def word_budget(interval, index):
    # Firmware 22.02 delivered the first 2 s sample at 3.988 s. The initial
    # integration adds one interval, but later words use the normal period.
    return max(4.0, (2 if index == 0 else 1) * interval + 2.0)


class Endpoint:
    def __init__(self, profile):
        bounds(profile)
        self.count = profile["count"]
        self.interval = single(profile["ms"] / 1000)
        self.limit = single(profile["charge_pc"] / CHARGE_SCALE)
        self.charge = 0.0
        self.index = 0
        self.result = None

    def feed(self, current):
        if self.result is not None:
            raise ValueError("i-t 截止后还有已交付样本")
        self.index += 1
        if self.index > self.count:
            raise ValueError("i-t 超出最长计划点数")
        # Exact existing original-host ADC accumulation. Zero first
        # current has no special ratio rule, unlike BE.
        self.charge = single(self.charge + single(current) * self.interval)
        reasons = []
        if self.limit and abs(self.charge) >= self.limit:
            reasons.append("charge")
        if self.index == self.count:
            reasons.append("time")
        if reasons:
            self.result = dict(index=self.index, charge_C=self.charge, reasons=reasons)
        return self.charge
