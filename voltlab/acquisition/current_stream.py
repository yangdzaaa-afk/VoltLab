"""Receive CPCR and ISTEP with an independent voltage window on every sample.

Limits and readings use raw volts relative to the reference electrode. This
layer has no device access. A notification is not a hardware stop confirmation.
"""

from dataclasses import dataclass

import numpy as np

from .decoders.adc import Receiver
from .decoders.potential_adc import Potential
from .decoders.pulse_adc import Packet


def _numeric(v, bound):
    return type(v) in (int, float) and -bound <= v <= bound


def drive_axis(plan):
    """Store intended currents, not DAC values or inferred electrode currents."""
    limits = dict(low=plan.low, high=plan.high)
    if plan.method == "ISTEP":
        return dict(
            **limits, cycles=plan.cycles, steps=[[s.number, s.count, s.ma] for s in plan.steps if s.count]
        )
    if plan.method == "CPCR":
        return dict(**limits, ramp=[plan.start_ma, plan.end_ma])
    raise ValueError("只支持电流斜坡和多电流阶跃")


@dataclass(frozen=True)
class Drive:
    low: float
    high: float
    length: int
    ramp: tuple = ()
    steps: tuple = ()

    @classmethod
    def from_axis(cls, spec, axis):
        if (
            not isinstance(spec, Potential)
            or spec.method not in ("CPCR", "ISTEP")
            or type(axis) is not dict
        ):
            raise ValueError("该通道不能指定电流程序")
        low, high = axis.get("low"), axis.get("high")
        if not all(_numeric(x, 10) for x in (low, high)) or low >= high:
            raise ValueError("请提供参比标度的有效电位窗口")
        args = low, high, spec.length
        if spec.method == "CPCR":
            r = axis.get("ramp")
            if (
                set(axis) != {"low", "high", "ramp"}
                or type(r) is not list
                or len(r) != 2
                or not all(_numeric(x, 400) for x in r)
                or r[0] == r[1]
            ):
                raise ValueError("电流斜坡需要两个不同的电流设定值")
            return cls(*args, ramp=tuple(r))
        cycles = axis.get("cycles")
        steps = axis.get("steps")
        if (
            set(axis) != {"low", "high", "steps", "cycles"}
            or type(cycles) is not int
            or not 1 <= cycles <= 10000
            or type(steps) is not list
            or not 1 <= len(steps) <= 12
        ):
            raise ValueError("请指定多电流阶跃与循环次数")
        number = total = 0
        for s in steps:
            if (
                type(s) is not list
                or len(s) != 3
                or type(s[0]) is not int
                or not number < s[0] <= 12
                or type(s[1]) is not int
                or not 1 <= s[1] <= 65535
                or not _numeric(s[2], 400)
            ):
                raise ValueError("请逐段指定原始行号、有效点数和电流")
            number = s[0]
            total += s[1]
        if total * cycles != spec.length:
            raise ValueError("电流程序的总点数与记录头不符")
        return cls(*args, steps=tuple(tuple(s) for s in steps))

    def columns(self, n):
        """For ramp point j, the intended current is evaluated at j × dt."""
        if not 0 <= n <= self.length:
            raise ValueError("超出电流程序的点数")
        if self.ramp:
            a, b = self.ramp
            return {"设定电流 / mA": a + (b - a) * (np.arange(1, n + 1) / self.length)}
        numbers, counts, amps = np.array(self.steps).T
        ends = counts.astype(int).cumsum()
        cycles, indices = np.divmod(np.arange(n), ends[-1])
        ids = np.searchsorted(ends, indices, side="right")
        return {"设定电流 / mA": amps[ids], "阶跃序号": numbers[ids], "循环序号": cycles + 1}


@dataclass(frozen=True)
class Trip:
    index: int
    time: float
    potential: float
    raw: int
    side: str
    limit: float

    def reason(self):
        label = "上限" if self.side == "high" else "下限"
        digits = 11 if f"{self.potential:.6g}" == f"{self.limit:.6g}" else 6
        return f"参比电位 {self.potential:.{digits}g} V 越过{label} {self.limit:.{digits}g} V，触发点不计入曲线"


class CurrentReceiver(Receiver):
    """Stop accepting samples before a violation, even in the fastest mode."""

    def __init__(self, spec, axis, *, notify=None):
        super().__init__(spec)
        self.drive = Drive.from_axis(spec, axis)
        if not float(spec.divider).is_integer() or 65535 * spec.divider >= 256**spec.size:
            raise ValueError("采样除数与原码字长不符")
        self.sample = self._guarded
        self.trip = None
        self.notify = notify

    def _guarded(self, raw, index, charge):
        spec = self.spec
        value = int.from_bytes(raw, "little")
        if value > 65535 * spec.divider:
            raise ValueError("电位读数超出累加器范围")
        # Do not pass a 32-bit sum through the native binary32 word()
        # implementation. It can erase a crossing even before calibration.
        midpoint = 32768 * spec.divider
        measured = (value - midpoint) * spec.full_scale / midpoint
        calibrated = (measured - spec.adc_zero) / spec.adc_gain
        v = -calibrated / spec.amplification
        if not self.drive.low <= v <= self.drive.high:
            high = v > self.drive.high
            self.trip = Trip(
                index,
                index * spec.interval,
                v,
                value,
                "high" if high else "low",
                self.drive.high if high else self.drive.low,
            )
            raise ValueError(self.trip.reason())
        return Packet(index, (value,), (calibrated,), (v,), None, None, None, None)

    def feed(self, chunk):
        points = super().feed(chunk)
        if self.trip:
            self.state = "limit"
            if self.notify is not None:
                self.notify(self.trip)
        return points

    def metadata(self):
        info = {
            "电位下限 / V vs. Ref.": self.drive.low,
            "电位上限 / V vs. Ref.": self.drive.high,
            "电流列说明": "按时序计算的设定值，未测量输出电流",
            "电位换算": "完整整数累加值，双精度标定与限值比较",
        }
        if self.drive.ramp:
            info["斜坡起点 / mA"], info["斜坡终点 / mA"] = self.drive.ramp
        if self.trip:
            t = self.trip
            info["越限读数"] = {
                "序号": t.index,
                "时间 / s": t.time,
                "电位 / V vs. Ref.": t.potential,
                "ADC 原码": t.raw,
                "方向": "上限" if t.side == "high" else "下限",
            }
        return info
