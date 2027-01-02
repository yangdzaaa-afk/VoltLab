"""Compile ECN independently of wiring. A reference offset is not a voltage fluctuation."""

from dataclasses import dataclass
from decimal import Decimal

from voltlab.acquisition.checks import noise


@dataclass(frozen=True)
class Measurement:
    channel: str
    interval: float
    duration: float
    gain: int
    code: int
    quiet: float
    count: int
    request: bytes
    step: float
    divider: int

    @property
    def start(self):
        return noise.startup(self.channel, self.code, self.quiet)

    def coefficients(self, rows):
        def find(channel):
            match = [r for r in rows if (r["channel"], r["span"]) == (channel, 10)]
            if len(match) != 1:
                raise ValueError("ECN 缺少对应 ADC 的唯一 10 V 标定")
            return match[0]

        return find(1), find(2) if self.channel == "IU" else None

    def spec(self, rows):
        return noise.calibrated(
            self.channel,
            self.step,
            self.count,
            self.divider,
            self.code,
            self.gain,
            "anodic",
            *self.coefficients(rows),
        )

    def configure(self, rows, ratio, reference):
        first, second = self.coefficients(rows)
        p = noise.build(
            self.channel,
            self.interval,
            self.count,
            first=first,
            second=second,
            reference=reference,
            amplification=self.gain,
            ratio=ratio,
            code=self.code,
            quiet=self.quiet,
            seconds=self.duration,
        )
        if p.setup[: len(self.start)] != self.start or self.request != p.request:
            raise ValueError("ECN 实测设置与审核计划不一致")
        return p


def compile_fields(fields):
    ch = {"i": "I", "e": "U", "both": "IU"}.get(fields["signal"])
    dt, duration, quiet = map(float, (fields["dt"], fields["duration"], fields["qt"]))
    gain = Decimal(str(fields["gain"]))
    if gain not in noise.GAINS or not 0 <= quiet <= 100000:
        raise ValueError("请核对 ECN 的电位增益和静置时长")
    if ch == "I" and gain != 1:
        raise ValueError("单独测量电流时，电位增益应为 1")
    code = noise.range_code(fields["sens"])
    n = noise.point_count(duration, dt)
    req, step, divider = noise.primary(ch, dt, n, int(gain), code=code, seconds=duration)
    return Measurement(ch, dt, duration, int(gain), code, quiet, n, req, step, divider)


def resolve(audit):
    p = compile_fields(audit["operationalPlan"]["fields"])
    if p.count != audit["nominalPoints"]:
        raise ValueError("ECN 的实际采样数与方案预览不符")
    if p.count < 2:
        raise ValueError("噪声曲线和统计需要至少两个独立采样点，请延长测量或缩短间隔")
    if p.count > 5_000_000:
        raise ValueError("ECN 记录超过本机单次采集 500 万点容量，未改变输入间隔或时长")
    return (
        p,
        dict(
            method="ECN",
            control="noise",
            points=p.count,
            mode=5,
            noiseSignal=p.channel,
            channels=len(p.channel),
            gain=p.gain,
            automatic=False,
            interval=p.interval,
            durationSeconds=p.duration,
            finalSeconds=p.interval * p.count,
            rangeCode=p.code,
            sensitivity=10.0**-p.code,
            noiseQuietSeconds=p.quiet,
            requiresReference="U" in p.channel,
            inputOnly=True,
            chargeLimitC=None,
            variable=False,
            hardwareVerified=False,
            divider=p.divider,
        ),
        audit,
    )
