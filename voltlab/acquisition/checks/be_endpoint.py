"""Finite, host-side BE endpoint evaluation, using original ADC coordinates.

Only the existing WE1 20-read, 100 ms, fixed range, no-pre-electrolysis
diagnostic is represented. A guard is not a completed experiment.
"""

from ..decoders.adc import single
from .be_history import Storage, clock

RATIO_SCALE = 1000  # thousandths of one percentage point
CHARGE_SCALE = 10**12  # picocoulombs
MAX_POINTS = 20
INTERVAL = 0.1


def thresholds(profile):
    if (
        type(profile) is not dict
        or profile.keys() != {"ratio_milli_pct", "charge_pc"}
        or any(type(v) is not int for v in profile.values())
        or not 0 <= profile["ratio_milli_pct"] <= 100 * RATIO_SCALE
        or not 0 <= profile["charge_pc"] <= 200_000_000
        or not any(profile.values())
    ):
        raise ValueError("BE 台架需明确截止条件：电流比 0–100% 或累计电量不超过 0.0002 C")
    return single(profile["ratio_milli_pct"] / RATIO_SCALE), single(profile["charge_pc"] / CHARGE_SCALE)


class Endpoint:
    def __init__(self, profile):
        self.ratio, self.charge = thresholds(profile)
        self.storage = Storage(clock(INTERVAL, automatic=False))
        self.result = None

    def feed(self, current):
        if self.result is not None:
            raise ValueError("BE 截止后还有读数，不能作为已交付数据")
        point = self.storage.feed(current)
        hits = []
        if self.ratio and point.ratio is not None and point.ratio < self.ratio:
            hits.append("ratio")
        if self.charge and abs(point.charge) >= self.charge:
            hits.append("charge")
        if hits:
            self.result = dict(index=point.index, ratio_pct=point.ratio, charge_C=point.charge, reasons=hits)
        return point
