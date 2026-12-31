"""PSA has two clocks. Preview duration is never a stop condition."""

from decimal import Decimal

from voltlab.acquisition.checks.stripping import MONITOR_SETTLE_MS
from voltlab.acquisition.decoders.adc import range_base, single

from .native_program import current
from .sample_current import checked as check_limits
from .sample_current import digital_ma


def resolve(audit):
    raw = audit["operationalPlan"]
    f = raw["fields"]
    p = current(raw)
    dt = Decimal(str(f["dt"]))
    if single(float(dt)) != p.timing.interval or dt * 1_000_000 != p.sample_us:
        raise ValueError("PSA 溶出间隔须为原厂时钟可表达的整微秒数")
    width = max(2, p.timing.mode) + 1 + int(p.timing.mode == 1)
    if width * 10 > 115200 * p.timing.interval:
        raise ValueError("该溶出间隔需高速缓存传输，本机逐点 USB 带宽不足")
    for key in ("deposit", "qt"):
        ms = Decimal(str(f[key])) * 1000
        if ms != ms.to_integral_value():
            raise ValueError("沉积、静置按主机整毫秒计时，请明确设定")
    if float(f["deposit"]) > 0 and not p.depositing:
        raise ValueError("沉积时间短于可执行周期")
    setting = str(f.get("psaGuard", "")).strip()
    guard = Decimal(setting) / dt if setting else Decimal(5_000_000)
    if guard != guard.to_integral_value() or not 1 <= guard <= 5_000_000:
        raise ValueError("溶出保护时长须为采样间隔的整数倍，最多保留 5,000,000 条原码")
    deposition_limit = min(5_000_000, int(p.duration * 1000)) if p.depositing else 0
    if p.depositing and Decimal(str(f["deposit"])) * 1000 <= MONITOR_SETTLE_MS:
        raise ValueError(f"沉积时间未超过监测量程稳定时间 {MONITOR_SETTLE_MS} ms，无法读取沉积电流")
    signed = p.ma if p.dep < p.end else -p.ma
    digital = digital_ma(p.code, p.drive)
    if signed and digital * signed <= 0:
        raise ValueError("溶出电流编码为零或方向改变，未启动")
    dep, end = float(f["ei"]), float(f["ef"])
    return (
        p,
        dict(
            method="PSA",
            control="stripping",
            mode=p.timing.mode,
            ending="device-tagged-end",
            nominalPoints=None,
            interval=p.timing.interval,
            guardPoints=int(guard),
            guardSeconds=float(dt * guard),
            guardExplicit=bool(setting),
            previewOnlySeconds=float(f["duration"]),
            depositionSeconds=float(f["deposit"]),
            quietSeconds=float(f["qt"]),
            chargeLimitC=None,
            automatic=False,
            channels=2 if p.depositing else 1,
            depositionV=dep,
            endpointV=end,
            lowV=min(dep, end),
            highV=max(dep, end),
            peakMA=max(abs(signed), abs(digital)),
            requestedMA=signed,
            digitalMA=digital,
            rangeCode=p.code,
            monitorSensitivity=range_base(p.monitor_range) if p.depositing else None,
            inputSpanV=p.span,
            amplification=p.amp,
            requiresDeviceRatio=p.depositing or abs(p.dep) > single(3.2767),
            hardwareVerified=False,
            depositionGuardPoints=deposition_limit,
            points=int(guard) + deposition_limit,
        ),
        audit,
    )


def checked(program, envelope):
    check_limits(program, envelope)
    sens = program["monitorSensitivity"]
    if sens and envelope["maxCurrentA"] > 9.8 * sens:
        raise ValueError("原厂沉积监测档无法核验此电流上限，请核对保护条件")
    return envelope
