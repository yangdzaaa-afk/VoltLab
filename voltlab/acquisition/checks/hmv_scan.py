"""Calibrated HMV trajectory. Rotation settings are commands, not feedback."""

from dataclasses import dataclass, replace
from hashlib import sha256
from struct import unpack_from

from ..ocpt import Timing
from ..requests import RDE_ZERO_HEADER, RDE_ZERO_WORDS
from . import dac, hydrodynamic
from .common import Program
from .native_adc import timed_setpoint


@dataclass(frozen=True, kw_only=True)
class Scan(Program):
    wave: hydrodynamic.Modulation

    @property
    def zero(self):
        return (
            self.wave.rpm == self.wave.modulation == 0
            and self.wave.table == RDE_ZERO_WORDS
            and not any(self.wave.speeds)
        )

    @property
    def initial(self):
        # Startup and quiet use only the high word. Slot 51 supplies
        # the remaining fraction and the signed 32-bit increment.
        high = int.from_bytes(self.setup[10][0][4:6], "little")
        return (high - 32768) * (10 * dac.scale(self.wave.ratio) / 32767)

    def bounds(self):
        q = self.wave
        delta = int.from_bytes(self.request[10:14], "little", signed=True)
        first = timed_setpoint(self, q.ratio)
        last = first + delta * (10 * dac.scale(q.ratio) / (32768 * 65536)) * q.count
        levels = (q.start, q.end, self.initial, first, last)
        return min(levels), max(levels)

    def channel(self, coeff):
        if coeff["channel"] != 1 or coeff["span"] != 10:
            raise ValueError("HMV 需要第一通道 10 V 标定")
        return replace(self.wave.channel(), adc_zero=coeff["zero"], adc_gain=coeff["gain"])


def encode(fields, code, ratio):
    cycles = float(fields["cycles"])
    if not cycles.is_integer():
        raise ValueError("HMV 每步调制周期数需要整数")
    q = hydrodynamic.hmv(
        float(fields["ei"]),
        float(fields["ef"]),
        float(fields["si"]) / 1000,
        float(fields["rpm"]),
        float(fields["modulation"]),
        float(fields["modfreq"]),
        int(cycles),
        decade=code,
        ratio=ratio,
    )
    if q.setup[17] != (RDE_ZERO_HEADER, 0) or len(q.table) != 400 or q.divider * 65535 >= 1 << 40:
        raise ValueError("HMV 转速表或采样计数异常")
    words = unpack_from("<37H", q.request, 4)
    timing = Timing(q.cycles / q.frequency, q.count, 5, *words[9:12], words[21], 0)
    return Scan(timing, q.setup, q.request, q.finish, reads=2, wave=q)


def describe(scan):
    q = scan.wave
    lo, hi = scan.bounds()
    return dict(
        control="hydrodynamic",
        channels=1,
        words=3,
        frameBytes=11,
        hostEnd=False,
        lowV=lo,
        highV=hi,
        startV=q.start,
        endV=q.end,
        incrementMV=q.increment * 1000,
        centerRPM=q.rpm,
        modulation=q.modulation,
        modulationHz=q.frequency,
        cycles=q.cycles,
        rpmLow=min(q.speeds),
        rpmHigh=max(q.speeds),
        tableSha256=sha256(q.table).hexdigest(),
        requiresEmptyRDE=scan.zero,
    )
