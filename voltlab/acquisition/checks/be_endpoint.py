"""Finite, host-side BE endpoint evaluation, using original ADC coordinates.

The count protects the passive WE1 stream. Neither reaching it nor the
editor's independent preview duration constitutes an endpoint.
"""

from ..decoders.adc import single
from .be_history import Storage, clock, pre_count

RATIO_SCALE = 1000  # thousandths of one percentage point
CHARGE_SCALE = 10**12  # picocoulombs
MAX_POINTS = 20
INTERVAL = 0.1


KEYS = {"ratio_milli_pct", "charge_pc"}
EXTENDED = KEYS | {"mv", "ms", "count"}


def pre_points(profile):
    if not profile or "pre_ms" not in profile:
        return 0
    return pre_count(profile["pre_ms"] / 1000, limit=4000)


def settings(profile):
    if (type(profile) is not dict or profile.keys() - {"auto"} not in (KEYS, EXTENDED, EXTENDED | {"pre_mv","pre_ms"})
            or profile.get("auto", 1) != 1
            or any(type(v) is not int for v in profile.values())):
        raise ValueError("BE 计划格式无效")
    ms, n = profile.get("ms",100), profile.get("count",MAX_POINTS)
    # 100 ohm minimum series impedance, with the existing 100 µA read guard.
    if (abs(profile.get("mv",5)) > 10 or not 100 <= ms <= 100000
            or not 2 <= n <= 4000 or n*ms>500000000):
        raise ValueError("BE 无源 WE1 按 100 Ω 及 100 µA 保护，限 ±10 mV，100–100000 ms，2–4000 点")
    if "pre_ms" in profile:
        # Check the startup, pre-bias and handoff across the fast 100 ohm path.
        if (
            max(abs(profile["pre_mv"]), abs(profile["pre_mv"] - profile["mv"])) > 10
            or not 2 <= pre_points(profile) <= 4000
        ):
            raise ValueError("WE1 预电解须有 2–4000 点，预电位及切换差值均不得超过 10 mV")
    return ms,n


def thresholds(profile):
    ms,n = settings(profile)
    if (
        not 0 <= profile["ratio_milli_pct"] <= 100 * RATIO_SCALE
        or not 0 <= profile["charge_pc"] <= ms * n * 100000
        or not (profile["ratio_milli_pct"] or profile["charge_pc"])
    ):
        raise ValueError("BE 需有效电流比或电量截止，电量不能超出保护点数与 100 µA 限值可达到的范围")
    return single(profile["ratio_milli_pct"] / RATIO_SCALE), single(profile["charge_pc"] / CHARGE_SCALE)


class Endpoint:
    def __init__(self, profile):
        self.ratio, self.charge = thresholds(profile)
        self.storage = Storage(clock(settings(profile)[0] / 1000, automatic="auto" in profile))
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


def check_handoff(stop):
    """Require an intact pre-stage exit, clean drain and independent echo."""
    from ..trailer import MARKER, inspect

    tail = inspect(stop)
    replies = stop.get("replies", [])
    if (
        tail.tail != MARKER
        or tail.excess
        or tail.interrupted
        or tail.marker != len(MARKER)
        or stop.get("format") != 1
        or not 400 <= stop.get("quiet_ms", 0) <= 3500
        or len(replies) != 2
        or replies[1] != "aa"
        or replies[0] not in ("e0" * n + "55" for n in range(33))
    ):
        raise ValueError("BE 预电解停止标记、排空或握手未确认，禁止进入正式电解")
