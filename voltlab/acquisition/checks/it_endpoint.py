"""Bounded i-t WE1 variable plan and original signed charge endpoint.

Original 21.02 ADC integrates I*dt, not |I|*dt. Its macro abortq compares
the absolute accumulated charge with a non-negative limit, inclusive.
"""

from dataclasses import replace

from .. import ocpt_run
from ..decoders.adc import single
from .common import RANGE, Internal, _finish, _setup

INTERVALS_MS = (20, 50, 100, 125, 200, 250, 500, 1000, 2000)
LEVELS_MV = (-10, -5, 0, 5, 10)
PROFILE_KEYS = {"ms", "count", "mv", "charge_pc"}
CHARGE_SCALE = 10**12
# Full 21.02 external transcript and ADC replay at every clock, through 3000 points.
# The internal-resistor and open-circuit limits are independent.
MAX_COUNT = 3000
MAX_DURATION_MS = MAX_COUNT * max(INTERVALS_MS)
LIMIT_CHARGE_PC = 200_000_000  # Original optional charge trip, not an output control.


def extended(profile):
    return type(profile) is dict and profile.keys() == PROFILE_KEYS


def has_charge(profile):
    return extended(profile) and bool(profile["charge_pc"])


def bounds(profile):
    if (
        not extended(profile)
        or any(type(v) is not int for v in profile.values())
        or profile["mv"] not in LEVELS_MV
        or profile["ms"] not in INTERVALS_MS
        or not 2 <= profile["count"] <= MAX_COUNT
        or profile["count"] * profile["ms"] > MAX_DURATION_MS
        or not 0 <= profile["charge_pc"] <= LIMIT_CHARGE_PC
    ):
        raise ValueError(
            "i-t WE1 支持 0、±5、±10 mV，20/50/100/125/200/250/500/1000/2000 ms，2–3000 点，选填电量截止至 0.0002 C"
        )


def program(profile):
    """The timer word depends on interval alone for this fixed integration path."""
    bounds(profile)
    mv, count = profile["mv"], profile["count"]
    interval = profile["ms"] / 1000
    # OCPT's public check is duration limited. Use the same validated timer
    # fields without broadening its dispatch domain. Slot 26 has a separate count.
    timer = replace(ocpt_run.plan(interval, 2), count=count)
    dac = 32768 + 10 * mv
    return Internal(
        "i-t",
        mv,
        interval,
        count,
        timer,
        _setup(ocpt_run.FILTER[interval], dac, 5 if interval == 0.02 else 6),
        ocpt_run._series(timer, dac=dac, range_code=RANGE, direction=int(mv < 0)),
        _finish(),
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
