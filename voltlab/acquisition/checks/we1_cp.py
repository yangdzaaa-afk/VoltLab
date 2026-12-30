"""Bounded timed CP settings for the original passive WE1 fixture only."""

from .chronopotentiometry import cp

KEYS = frozenset(("cath_ua", "an_ua", "cath_ms", "an_ms", "sample_ms"))


def build(profile, *, reverse, segments):
    if (type(profile) is not dict or profile.keys() != KEYS
            or any(type(v) is not int for v in profile.values())
            or type(reverse) is not bool or type(segments) is not int or not 1 <= segments <= 4):
        raise ValueError("WE1 CP 参数格式无效")
    a, b = profile["cath_ua"], profile["an_ua"]
    ct, at, dt = profile["cath_ms"], profile["an_ms"], profile["sample_ms"]
    # The original passive fixture has a nominal 100 + 1000 Ω path.
    # 20 µA gives at most 22 mV steady state, not a sample or accuracy claim.
    if (not 5 <= a <= 20 or not 5 <= b <= 20 or dt not in (20, 50)
            or any(not 2 * dt <= t <= 2000 or t % dt for t in (ct, at))):
        raise ValueError("WE1 CP 限每极性 5–20 µA 整数、20/50 ms 采样、各段至少两个整采样周期")
    n = (segments // 2 + int(segments % 2 and not reverse),
         segments // 2 + int(segments % 2 and reverse))
    duration = n[0] * ct + n[1] * at
    if duration > 2000:
        raise ValueError("WE1 CP 计划最长 2 s")
    # Factory CP field polarity is reversed relative to physical oxidation+.
    p = cp(a / 1000, -b / 1000, ct / 1000, at / 1000, segments, dt * 1000,
           first="a" if reverse else "c", low=-0.05, high=0.05)
    if p.counts != (ct // dt, at // dt, 0, 0) or p.voltage_count != duration // dt:
        raise ValueError("原厂 CP 时序与完整段数不符")
    return p


def wire_request(plan, packet):
    """Timed CP on the pinned 22.02 firmware, preserving the 21.02 packet separately."""
    # Word 15 selects the segment count. Hold duration words follow the
    # high/low DAC order, whereas the plan stores low/high.
    if plan.current_count:
        packet = packet[:30] + packet[32:34] + packet[30:32] + packet[34:]
    return packet[:34] + plan.segments.to_bytes(2, "little") + packet[36:]


def phases(plan):
    """Segment sequence and physical signed current (setpoint, not measured)."""
    first = int(plan.first == "a")
    for phase in range(plan.segments):
        tag = first ^ (phase % 2)
        for _ in range(plan.counts[tag]):
            yield phase + 1, tag, -(plan.cathodic, plan.anodic)[tag]
        for _ in range(plan.counts[tag + 2]):
            # Firmware 22.02 uses tag 3 (word 29) for cathodic low
            # hold, tag 2 (word 30) for anodic high hold.
            yield phase + 1, 3 - tag, None


def summary(plan):
    hold = dict(holdPoints=plan.current_count, voltagePoints=plan.voltage_count,
                lowHoldPoints=plan.counts[2], highHoldPoints=plan.counts[3]) if plan.current_count else {}
    return dict(**hold, cathodicPoints=plan.counts[0], anodicPoints=plan.counts[1], segments=plan.segments,
                initial=plan.first, scope="vendor-replay-and-synthetic-usb", hardwareVerified=False)
