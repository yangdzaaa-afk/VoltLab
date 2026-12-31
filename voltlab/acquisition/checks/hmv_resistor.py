"""Fixed internal and parameterized passive HMV with an unused RDE output.

Both routes use 200 DAC midpoint words and require empty RDE jacks.
Only the external route uses the passive WE1 fixture.
"""

import struct
from dataclasses import dataclass, replace

from ..ocpt import Timing
from ..ocpt_run import _packet
from ..requests import RDE_ZERO_HEADER as UPLOAD
from ..requests import RDE_ZERO_WORDS as IDLE
from . import hydrodynamic
from .common import Internal

RESET = _packet(84, 32768)
POINTS = 12
FREQUENCY = 2
WIDTH = 12
INTERVAL = 0.5


@dataclass(frozen=True, kw_only=True)
class Program(Internal):
    native: hydrodynamic.Modulation
    frequency: float = FREQUENCY

    @property
    def pulse(self):
        return True

    def settings(self):
        return dict(method="HMV", up=self.up, rde_disconnected=True)

    def channel(self, coeff):
        # The 51 receiver uses raw accumulations, including their common DC
        # component. The checked coefficients are needed for the start gate.
        return replace(self.native.channel(), adc_zero=coeff["zero"], adc_gain=coeff["gain"])

    def coordinates(self):
        return (self.native.coordinate(j) for j in range(1, self.count + 1))


def resolve(settings, ratio=1.0):
    if (
        not isinstance(settings, dict)
        or set(settings) != {"method", "up", "rde_disconnected"}
        or settings.get("method") != "HMV"
        or type(settings.get("up")) is not bool
        or settings.get("rde_disconnected") is not True
    ):
        raise ValueError("HMV 仅支持电极全断开、背面 RDE 两孔均空置的零转速内阻检查")
    up = settings["up"]
    q = hydrodynamic.hmv(
        0, (WIDTH if up else -WIDTH) / 1000, 0.001, 0, 0, FREQUENCY, 1, decade=4, ratio=ratio
    )
    w = struct.unpack_from("<37H", q.request, 4)
    if (
        q.table != IDLE
        or any(q.speeds)
        or q.setup[17] != (UPLOAD, 0)
        or q.finish[-2] != (RESET, 2)
        or q.count != POINTS
        or w[:3] != (32768, 32768, 0)
        or w[7:9] != (4, 0)
        or w[15:19] != (POINTS, 0, 1, 1)
        or w[21] != 1244
        or w[24:26] != (1, int(up))
    ):
        raise ValueError("HMV 零转速检查的转速表、时钟或范围错误")
    return Program(
        method="HMV",
        mv=0,
        interval=INTERVAL,
        count=POINTS,
        timing=Timing(INTERVAL, POINTS, 5, *w[9:12], w[21], 0),
        setup=q.setup,
        request=q.request,
        finish=q.finish,
        width=WIDTH,
        up=up,
        frequency=FREQUENCY,
        native=q,
    )


def external(profile, reverse, ratio):
    """Apply passive WE1 timing and wiring limits only after native encoding."""
    if profile.keys() != {"end_mv", "step_mv", "mhz", "cycles"}:
        raise ValueError("HMV 外接扫描字段不符")
    end, step = profile["end_mv"], profile["step_mv"]
    cycles, frequency = profile["cycles"], profile["mhz"] / 1000
    if not (10 <= abs(end) <= 20 and 1 <= step <= 20 and abs(end) % step == 0 and reverse == (end < 0)):
        raise ValueError("HMV 无源 WE1 要求从 0 起扫至 ±10–20 mV，步长须整除跨度")
    q = hydrodynamic.hmv(0, end / 1000, step / 1000, 0, 0, frequency, cycles, decade=4, ratio=ratio)
    interval = cycles / q.frequency
    if (
        q.table != IDLE
        or any(q.speeds)
        or q.setup[17] != (UPLOAD, 0)
        or q.finish[-2] != (RESET, 2)
        or q.count != abs(end) // step
        or q.count < 2
        or q.count * cycles * 1000 > 7 * profile["mhz"]
        or q.divider * 65535 >= 1 << 40
    ):
        raise ValueError("HMV 需零转速、至少两点、总采集不超过 7 s，累加值须适合五字节")
    w = struct.unpack_from("<37H", q.request, 4)
    return Program(
        method="HMV",
        mv=0,
        interval=interval,
        count=q.count,
        timing=Timing(interval, q.count, 5, *w[9:12], w[21], 0),
        setup=q.setup,
        request=q.request,
        finish=q.finish,
        width=abs(end),
        up=not reverse,
        frequency=frequency,
        native=q,
    )


def canonical(plan):
    return resolve(plan.settings(), plan.native.ratio)


def verification(plan):
    return dict(
        ratio=plan.native.ratio,
        dc=list(struct.unpack_from("<4H", plan.request, 6)),
        rpm=0,
        modulation=0,
        words=200,
        level=32768,
        ticks=plan.native.ticks,
    )


def recheck(plan, report):
    if not isinstance(report, dict):
        raise ValueError("缺少 HMV 零转速参考系数")
    calibrated = resolve(plan.settings(), report.get("ratio"))
    if report != verification(calibrated):
        raise ValueError("HMV 零转速条件与本机复算不符")
    return calibrated


def prepare(link, plan):
    if plan != canonical(plan) or plan.native.table != IDLE:
        raise ValueError("只允许零转速内阻检查")
    reply = link.request(UPLOAD, table=IDLE, size=1, timeout=1.0)
    info = link.trace["wave"] = dict(bytes=len(IDLE), level=32768, reply=reply[0])
    check_wave(info)


def check_wave(info):
    # W was observed on other table writes. Use it as a conservative acceptance
    # criterion here; the host alone does not prove the firmware response.
    # Never continue to 51 with a missing or unexpected acknowledgement.
    if info != dict(bytes=len(IDLE), level=32768, reply=87):
        raise ValueError("HMV 零转速表写入回执未确认，未接受采集结果")
