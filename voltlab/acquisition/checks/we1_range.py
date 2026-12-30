"""Range and readback guards for the passive Corrtest WE1 branch only."""

from dataclasses import asdict

from ..decoders.adc import Channel, offset_voltage, single
from ..ocpt_run import _packet
from .common import RANGE, Internal, _finish, input_setup

CODES = {3: "0.001", 2: "0.01"}
# WE1 to RE = 100 ohm + (1 kohm || 100 uF), RE to CE = 1 kohm.
# Initially discharged, a 1 V step needs 11 V including the CE resistor.
# The ramp can reach the manufacturer's 1.1 V steady reference separately.
START_MV = 1000
PEAK_MV = 1100


def active(plan):
    return isinstance(plan, Ranged) and plan.range_code in CODES


def limits(plan):
    start = abs(plan.mv) / 1000
    peak = max(start, abs(getattr(plan, "low_mv", 0)) / 1000, abs(getattr(plan, "high_mv", 0)) / 1000)
    # Envelope, not an estimate of measured current. Leave margin for ADC
    # error and RC tolerances. Five nominal RC time constants are < 50 ms.
    steady = max(100e-6, 1.5 * (peak / 1100 + plan.rate / 1000 * 100e-6))
    initial = max(steady, 1.2 * start / 100)
    if start > START_MV / 1000 or peak > PEAK_MV / 1000 or initial > 9 * float(CODES[plan.range_code]):
        raise ValueError("WE1 无源负载要求起点在 ±1 V 内、扫描在 ±1.1 V 内，起始电流须留出量程余量")
    return dict(
        sensitivityAV=float(CODES[plan.range_code]),
        initialA=initial,
        steadyA=steady,
        transientS=0.05,
        **(dict(automatic=True, initialRangeCode=plan.range_code) if plan.timing.mode == 14 else {}),
    )


def current_limit(plan, index):
    bounds = limits(plan)
    return bounds["initialA"] if index * plan.interval <= bounds["transientS"] else bounds["steadyA"]


def startup_ok(plan, observed, tolerance):
    expected = plan.mv / 1000 if active(plan) else 0
    return abs(observed - expected) <= tolerance


class _ExternalChannel(Channel):
    def offset(self, count):
        # 21.02 keeps the quotient in x87 until after the calibration offset.
        return offset_voltage(count, single(self.divider), self.full_scale, single(self.adc_zero))


class Ranged(Internal):
    """Only the external plan compiler can select a non-default decade."""

    def channel(self, coeff):
        base = super().channel(coeff)
        return _ExternalChannel(**asdict(base)) if active(self) else base

    def __post_init__(self):
        if self.range_code == RANGE:
            super().__post_init__()
            return
        auto = self.timing.mode == 14
        expected = input_setup(self.range_code, self.setup)
        if auto:
            if self.method not in ("CV", "LSV") or len(expected) != 20:
                raise ValueError("自动量程仅适用于已核对的扫描")
            expected[6] = (_packet(145, 1), 0)
            expected[-1] = (_packet(6, int.from_bytes(expected[0][0][4:6], "little"), 4, 5), 100)
        if (
            type(self.range_code) is not int
            or not active(self)
            or self.method not in ("CV", "LSV", "i-t")
            or self.sensitivity != single(float(CODES[self.range_code]))
            or self.request[18:20] != self.range_code.to_bytes(2, "little")
            or self.request[4:6] != (32768 + self.mv * 10).to_bytes(2, "little")
            or len(self.setup) != 19 + int(auto)
            or (self.request[42:44] == bytes((14, 0))) != auto
            or self.setup[9][0] != _packet(3, 32768 + self.mv * 10)
            or tuple(expected) != self.setup
            or any(packet[:2] == b"\x02\x00" for packet, _ in self.setup)
            or self.finish != _finish()
        ):
            raise ValueError("WE1 灵敏度、量程与采集请求不一致")
        limits(self)
