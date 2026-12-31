"""Offline PSA: keep the deposition monitor separate from the stripping voltages.

The count of slot 7 reads depends on the wall clock. A recording must supply
both the timestamps and actual complete values. This module cannot open a port.
"""

from dataclasses import dataclass

from ..decoders.adc import _check, offset_voltage, range_base, single, word
from ..decoders.potential_adc import Potential
from ..ocpt import Timing, _clock
from ..ocpt_run import _packet
from . import chronopotentiometry as cp
from . import current_ramp as cr
from . import galvanostatic as g

MONITOR_SETTLE_MS = 18


@dataclass(frozen=True)
class DepositionPoint:
    elapsed_ms: int
    current: float
    raw: int
    native_charge: float


class DepositionMonitor:
    """Consume actual elapsed milliseconds, independently of the stripping sample clock."""

    def __init__(self, plan, coeff):
        if coeff.get("channel") != 1 or coeff.get("span") != 10:
            raise ValueError("沉积阶段需要第一通道 10 V 满标度标定")
        _check(coeff.get("zero"), "零点", -10.0, 10.0)
        _check(coeff.get("gain"), "增益", 1.0e-6, 1.0e6)
        self.plan = plan
        self.zero = single(coeff["zero"])
        self.gain = single(coeff["gain"])
        self.sensitivity = range_base(plan.monitor_range)
        self.total = 0.0
        self.count = 0
        self.prior = 0
        self.previous_current = None
        self.integral = 0.0

    def append(self, elapsed, data):
        if (
            not self.plan.depositing
            or type(elapsed) is not int
            or not self.prior < elapsed <= int(self.plan.duration * 1000)
        ):
            raise ValueError("沉积读数时刻和沉积阶段不符")
        if not isinstance(data, bytes) or len(data) != 4 or int.from_bytes(data, "little") > 9999 * 65535:
            raise ValueError("沉积电流数据不完整或超过累积上限")
        # The monitor rounds the uncorrected voltage before subtracting zero.
        v = offset_voltage(word(data), 9999, 10.0, 0.0)
        dv = single(single(v - self.zero) / self.gain)
        current = single(dv * self.sensitivity)
        if self.plan.positive == "cathodic":
            current = -current
        self.total = single(self.total + current)
        self.count += 1
        # Preserve the 21.02 running mean times the previous timestamp (0x70AE48).
        native = single(self.total / self.count * self.prior / 1000)
        # Also integrate between observed times, without guessing I(0).
        if self.previous_current is not None:
            self.integral += (self.previous_current + current) * 0.5 * (elapsed - self.prior) / 1000
        self.previous_current = current
        self.prior = elapsed
        return DepositionPoint(elapsed, current, int.from_bytes(data, "little"), native)


def _monitor_range(amps):
    # The last match in 0x70AB29..0x70AD2D wins (notably at exactly 1 mA).
    for i in range(9):
        if amps > single(10.0 ** (-2 - i)):
            return i
    return 9


def wide_dac(v, coeff):
    gain = coeff.get("hold_gain")
    _check(gain, "保持电位标定", 0.000001, 2)
    n = int((single(v) * 32767 / 10 / single(gain) + 32768) * 65536 + single(0.1))
    if not 0 <= n <= 0xFFFFFFFF:
        raise ValueError("沉积电位超出输出范围")
    return n >> 16


@dataclass(frozen=True)
class Stripping:
    dep: float
    end: float
    ma: float
    duration: float
    quiet: float
    sample_us: int
    positive: str
    timing: Timing
    span: float
    amp: int
    monitor_range: int
    code: int
    drive: int
    finish: tuple
    method = "PSA"

    @property
    def depositing(self):
        return self.duration > 1e-6

    def monitor(self, readings, coeff):
        """Pairs of elapsed milliseconds at read start and the slot 7 body."""
        state = DepositionMonitor(self, coeff)
        return tuple(state.append(elapsed, data) for elapsed, data in readings)

    def setup(self, coeff, monitor_count):
        if type(monitor_count) is not int or not 0 <= monitor_count <= min(
            1000000, int(self.duration * 1000)
        ):
            raise ValueError("沉积监测条数与时间不符")
        base = list(g.prepare_us(100, single(self.ma / 1000)))
        primary = abs(self.dep) <= single(3.2767)
        a = g.dac(self.dep) if primary else 32768
        b = 32768 if primary else wide_dac(self.dep, coeff)
        base[9:11] = [(_packet(3, a), 2), (_packet(4, b), 2)]
        if self.depositing:
            base.extend(
                [
                    (_packet(91, 0), 3),
                    (_packet(3, 32768), 2),
                    (_packet(4, wide_dac(self.dep, coeff)), 2),
                    (_packet(91, 1), 3),
                    (_packet(31), 100),
                    (_packet(33, 0), 100),
                    (_packet(84, 32768), 2),
                    (_packet(6, 1, 0, 5), 100),
                    (_packet(0, self.monitor_range), MONITOR_SETTLE_MS),
                ]
            )
            base.extend([(_packet(7, 0, 9999), 0)] * monitor_count)
            base.extend(base[14:16])
        base.append(base[0])
        if self.quiet > 0:
            base.extend([*base[9:11], (_packet(5, 32768, 0), 2)])
            if self.depositing:
                base.append((_packet(84, 32768), 2))
        base.extend([base[0], (_packet(1), 17)])
        if self.depositing and self.quiet == 0:
            base.append((_packet(84, 32768), 2))
        base.extend(
            [
                (_packet(3, 32768), 2),
                (_packet(4, 32768), 2),
                (_packet(8, 0, int(self.amp == 100), int(self.amp >= 10)), 5),
                (_packet(9, int(self.span == 10), 1), 5),
                base[0],
                (_packet(48), 0),
                (_packet(93, 1), 3),
                (_packet(92, 1), 3),
                (_packet(40, self.code), 5),
            ]
        )
        return tuple(base)

    def channel(self, coeff):
        if coeff.get("channel") != 1 or coeff.get("span") != self.span:
            raise ValueError("溶出阶段标定与量程不符")
        t = self.timing
        # Length is supplied by the recording. The 1 in slot 28 is not
        # a count of samples and the terminator must be present to finish.
        return Potential(
            "PSA",
            t.mode,
            1,
            self.span,
            coeff["zero"],
            coeff["gain"],
            t.interval,
            divider=t.low,
            amplification=self.amp,
        )

    def request(self, coeff):
        t = self.timing
        w = [0] * 37
        w[:2] = [32768, 32768]
        w[5:8] = [self.drive, self.drive, self.code]
        w[9:12] = [t.reload, t.prescale, t.factor or 0]
        w[15:22] = [1, 0, 1, 1, t.mode, 0, t.low]
        w[24:26] = [2, int(self.dep < self.end)]
        w[29:31] = [self.code, self.code]
        w[32:36] = cr.thresholds(self.channel(coeff), *sorted((self.dep, self.end)))
        return _packet(28, *w)

    def decode(self, raw, coeff, *, capacity=4000):
        return cp.split_tagged(raw, self.channel(coeff), capacity=capacity)


def psa(dep, end, ma, duration, quiet, sample_us, *, positive="anodic"):
    """Default PSA settings path (both stripping options set, no accessories)."""
    if any(not g._finite(v) or abs(v) > 10 for v in (dep, end)) or single(dep) == single(end):
        raise ValueError("沉积电位和终止电位应不同，且在 ±10 V 以内")
    if not g._finite(ma) or not 0 <= ma <= 400 or positive not in ("anodic", "cathodic"):
        raise ValueError("请核对溶出电流幅值和显示方向")
    if (
        not g._finite(duration)
        or not 0 <= duration <= 1e6
        or not g._finite(quiet)
        or not 0 <= quiet <= 1e5
    ):
        raise ValueError("请核对沉积和静置时间")
    if type(sample_us) is not int or not 100 <= sample_us <= 50000000:
        raise ValueError("溶出间隔应为 100 µs 至 50 s 的整微秒数")
    dt = single(sample_us / 1e6)
    mode, divider = g.sample_mode(dt, allow_two=False)
    t = Timing(dt, 1, mode, *_clock(dt), divider, 0)
    span, amp = cr.input_range(*sorted((dep, end)))
    a = single(ma / 1000)
    code, level = g.range_setting(a)
    drive = g.dac(0.0 if a <= 1e-11 else -level if dep < end else level)
    tail = g.finish()
    return Stripping(
        single(dep),
        single(end),
        ma,
        single(duration),
        single(quiet),
        sample_us,
        positive,
        t,
        span,
        amp,
        _monitor_range(a),
        code,
        drive,
        (*tail[:2], (_packet(47), 0), *tail[2:]),
    )


def external(profile, reverse):
    """Bounds of the passive WE1 check, separate from the native PSA encoder."""
    if profile.keys() != {"dep_mv", "end_mv", "current_ua", "deposit_ms", "sample_us"}:
        raise ValueError("PSA 外接沉积和溶出字段不完整")
    dep, end = profile["dep_mv"], profile["end_mv"]
    ua, ms, us = profile["current_ua"], profile["deposit_ms"], profile["sample_us"]
    if not (
        reverse == (dep < 0)
        and dep * end < 0
        and max(abs(dep), abs(end)) <= 20
        and 10 <= ua <= 20
        and 500 <= ms <= 2000
        and 10000 <= us <= 20000
    ):
        raise ValueError("PSA 无源 WE1 需异号电位且均不超过 20 mV、10–20 µA、沉积 0.5–2 s、采样 10–20 ms")
    return psa(dep / 1000, end / 1000, ua / 1000, ms / 1000, 0, us)
