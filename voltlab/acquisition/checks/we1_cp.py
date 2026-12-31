"""CP settings and tagged switching for the original passive WE1 fixture only."""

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
    """Apply the 22.02 field order, preserving the 21.02 packet separately."""
    if variable(plan):
        # The threshold pair is stored as two decreasing ADC sums. Short
        # holds use separate calibrated DAC words and must retain polarity.
        if int.from_bytes(packet[68:72], "little") <= int.from_bytes(packet[72:76], "little"):
            raise ValueError("标定后无法区分 CP 换向阈值")
        if (plan.counts[3] and int.from_bytes(packet[4:6], "little") <= 32768) or (
            plan.counts[2] and int.from_bytes(packet[6:8], "little") >= 32768
        ):
            raise ValueError("CP 电位保持目标在标定后不能保持指定极性")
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


# Separate from the requested switch levels. This is the existing 50 mV
# diagnostic envelope of the original passive fixture, never a sample rating.
GUARD_UV = 50_000


def variable(plan):
    return getattr(plan, "method", None) == "CP" and not plan.timed


class Switching:
    """Verify an actual CP prefix, including the final hold before terminal 63."""

    def __init__(self, plan):
        if not variable(plan):
            raise ValueError("需要电位优先 CP 计划")
        self.plan = plan
        self.segment = 1
        self.side = int(plan.first == "a")
        self.remaining = 0
        self.count = 0
        self.lengths = []
        self.hold_transitions = []
        self.last_voltage = None

    def _advance(self):
        self.segment += 1
        self.side ^= 1
        self.count = 0
        self.last_voltage = None

    def _end_current(self):
        self.lengths.append(self.count)
        self.remaining = self.plan.counts[self.side + 2]
        if not self.remaining:
            self._advance()

    def accept(self, tag, value):
        p, side, segment = self.plan, self.side, self.segment
        if segment > p.segments:
            raise ValueError("CP 已完成全部换向段，仍收到额外数据")
        # 22.02 can report a programmed hold before a stored voltage
        # reaches the limit. The hold is evidence of the mode change,
        # never a substitute voltage sample. Only the passive WE1 path
        # has the polarity and load checks needed for this transition.
        if not self.remaining and tag == 3 - side and p.counts[side + 2]:
            sign = 1 if side else -1
            if self.last_voltage is None or not (self.last_voltage * sign > 0 and value * sign > 0):
                raise ValueError("CP 保持前缺少同极性电位或首个保持电流方向不符")
            self.hold_transitions.append(segment)
            self._end_current()
        expected = 3 - side if self.remaining else side
        if tag != expected:
            raise ValueError("CP 电位优先状态与实际换向或保持顺序不符")
        if self.remaining:
            self.remaining -= 1
            if not self.remaining:
                self._advance()
            return segment, tag, None
        self.count += 1
        reached = value >= p.high if side else value <= p.low
        self.last_voltage = value
        if reached:
            self._end_current()
        elif self.count >= p.counts[side]:
            raise ValueError(f"CP 第 {segment} 段达到保护时长，尚无实测电位到阈证据")
        return segment, tag, -(p.cathodic, p.anodic)[tag]

    def finish(self):
        if self.segment != self.plan.segments + 1 or sum(self.lengths) < 2:
            raise ValueError("CP 结束前未收齐换向段、保持电流或至少两个电位读数")
        return self.lengths.copy()


def summary(plan):
    hold = dict(holdPoints=plan.current_count, voltagePoints=plan.voltage_count,
                lowHoldPoints=plan.counts[2], highHoldPoints=plan.counts[3]) if plan.current_count else {}
    if variable(plan):
        hold.update(switch="potential", guardUV=GUARD_UV, lowV=plan.low, highV=plan.high)
    return dict(**hold, cathodicPoints=plan.counts[0], anodicPoints=plan.counts[1], segments=plan.segments,
                initial=plan.first, scope="vendor-replay-and-synthetic-usb", hardwareVerified=False)
