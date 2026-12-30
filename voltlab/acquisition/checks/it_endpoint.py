"""Bounded i-t WE1 variable plan and original signed charge endpoint.

Original 21.02 ADC integrates I*dt, not |I|*dt. Its macro abortq compares
the absolute accumulated charge with a non-negative limit, inclusive.
"""

from ..decoders.adc import single

INTERVALS_MS = (20, 50, 100, 125, 200, 250, 500)
LEVELS_MV = (-5, 0, 5)
PROFILE_KEYS = {"ms", "count", "mv", "charge_pc"}
CHARGE_SCALE = 10**12
MAX_DURATION_MS = 2000
MAX_COUNT = 100
LIMIT_CHARGE_PC = 200_000_000  # 100 µA * 2 s, fixture protection envelope


def extended(profile):
    return type(profile) is dict and profile.keys() == PROFILE_KEYS


def has_charge(profile):
    return extended(profile) and bool(profile["charge_pc"])


def mode5_pilot(profile):
    """One bounded passive-load qualification, not unrestricted electrolysis.

    The original host's +5 mV / 500 ms mode-5 request and raw receive
    were independently replayed. A 10 s run changes only the point count;
    keep a mandatory charge limit within the previous 0.0002 C budget.
    """
    return (extended(profile) and all(type(v) is int for v in profile.values())
            and profile["ms"] == 500 and profile["count"] == 20
            and profile["mv"] == 5 and 0 < profile["charge_pc"] <= LIMIT_CHARGE_PC)


def bounds(profile):
    if (
        not extended(profile)
        or any(type(v) is not int for v in profile.values())
        or profile["mv"] not in LEVELS_MV
        or profile["ms"] not in INTERVALS_MS
        or not 2 <= profile["count"] <= MAX_COUNT
        or (profile["count"] * profile["ms"] > MAX_DURATION_MS and not mode5_pilot(profile))
        or not 0 <= profile["charge_pc"] <= LIMIT_CHARGE_PC
    ):
        raise ValueError("i-t WE1 限原始 −5/0/+5 mV、已核对间隔、2–100 点、不超过 2 s 与 0.0002 C；另允许 +5 mV、500 ms、10 s 且必须设电量截止的无源台架待验方案")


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
