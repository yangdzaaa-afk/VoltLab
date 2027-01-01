"""Compile the editor's physical impedance settings independently of any load."""

from decimal import Decimal
from math import sqrt

from voltlab.acquisition.checks import fft_clock, frequency, impt_clock, spectral
from voltlab.data.impedance_program import legacy_biases

from .bench_impedance import impedance, number

METHODS = frozenset(("eis", "impe", "impt"))


def sweep_code(fields):
    scale = number(fields["sens"])
    for code in range(1, 13):
        if scale == Decimal(10) ** (-code):
            if fields["auto"] == "on" and code != 4:
                raise ValueError("自动扫频不采用手动灵敏度，请关闭自动选档或恢复默认量程字段")
            return code
    raise ValueError("扫频手动灵敏度须选 1e-1 至 1e-12 A/V 的整十倍档位")


def sweep(fields, cfg):
    hz = fields.get("lineHz", "50")
    if hz not in ("50", "60"):
        raise ValueError("低频积分工频请选择 50 或 60 Hz")
    return frequency.Sweep(
        cfg["low"],
        cfg["high"],
        cfg["density"],
        mv=float(fields["ei"]) * 1000,
        amplitude_mv=cfg.get("amplitude_mv", 5),
        automatic=fields["auto"] == "on",
        range_code=sweep_code(fields),
        line_hz=int(hz),
    )


def synchronization(plan):
    if plan.range_code <= 7 or plan.low >= 100:
        return {}
    return dict(
        lineFrequencyHz=plan.line_hz,
        nominalFrequencyHz=[t.frequency for t in frequency.tones(plan.low, plan.high, plan.density)],
        integrationCycles=[t.cycles if t.integrated else None for t in plan.tones],
    )


def resolve(audit):
    row = audit["operationalPlan"]
    tech, fields = row["tech"], row["fields"]
    if number(fields["qt"]) != 0:
        raise ValueError("阻抗起始电位静置的原厂时序尚未核对，当前仅接受明确的 0 s")
    if fields["auto"] not in ("on", "off"):
        raise ValueError("请明确自动量程设置")
    cfg = impedance(tech, fields, external=True, sample=True)
    method = cfg["method"]
    start = float(fields["ei"])
    amp = float(fields["amp"])
    automatic = fields["auto"] == "on"
    timed = method == "IMPT"
    details = {}
    dc = [start]
    if method == "IMP":
        low, high, ppd = cfg["low"], cfg["high"], cfg["density"]
        if low < 100 and (low, high, ppd) not in frequency.EXTERNAL_LOW_BANDS:
            raise ValueError("该低频组合的外接相位时钟和收尾尚未核对")
        plan = sweep(fields, cfg)
        details.update(synchronization(plan), excitationBands=plan.excitation_bands())
        tones = plan.tones
        if not 3 <= len(tones) <= 101:
            raise ValueError("当前已核对的原厂扫频时钟应包含 3 至 101 个实际频点")
        details.update(
            frequencyHz=[tone.frequency for tone in tones],
            synthesizedHz=[tone.synthesized for tone in tones],
            windowBytes=[tone.size for tone in tones],
            slots=[53 if tone.integrated else 100 if tone.interleaved else 99 for tone in tones],
            nominalPoints=audit["nominalPoints"],
        )
    else:
        hz, code = cfg["frequency"], cfg.get("range_code", 4)
        kwargs = dict(amplitude_mv=amp, start_mv=start * 1000, range_code=code, automatic=automatic)
        if timed:
            spacing, duration = cfg["spacing_ms"], cfg["duration_ms"]
            windows, elapsed = impt_clock.bounds(spacing, duration)
            plan = spectral.Timed(method, hz, windows, 0, True, spacing, duration, **kwargs)
            details.update(
                ending="native-timed-window",
                spacingSeconds=spacing / 1000,
                durationSeconds=duration / 1000,
                endpointGuardPoints=windows,
                endpointGuardSeconds=elapsed / 1000,
                nominalPoints=audit["nominalPoints"],
            )
        else:
            stop, step = float(fields["ef"]), cfg["step_mv"]
            dc = legacy_biases(start, stop, step / 1000).tolist()
            if len(dc) > 10000:
                raise ValueError("超出本机单次 FFT 原始窗容量，未改动步长")
            plan = spectral.Check(method, hz, len(dc), step, cfg["up"], target_mv=stop * 1000, **kwargs)
            if list(plan.positions()) != dc:
                raise ValueError("原厂偏置序列不一致")
            details.update(finalPotentialV=dc[-1], stepMV=step, nominalPoints=audit["nominalPoints"])
        details.update(
            frequencyHz=[hz],
            synthesizedHz=[fft_clock.details(hz)["synthesizedFrequencyHz"]],
            initialRangeCode=code,
            voltageGain=plan.ac.gain,
            excitationWord=plan.ac.word,
            windowBytes=spectral.SAMPLE_SIZE,
        )
    return (
        plan,
        dict(
            method=method,
            control="impedance",
            mode=plan.mode,
            points=plan.count,
            interval=plan.interval,
            automatic=automatic,
            chargeLimitC=None,
            amplitudeMV=amp,
            initialPotentialV=start,
            lowV=min(dc),
            highV=max(dc),
            peakV=amp * sqrt(2) / 1000,
            sensitivityAV=float(fields["sens"]),
            variable=timed,
            hardwareVerified=False,
            requiresDeviceRatio=True,
            **details,
        ),
        audit,
    )


def checked(program, envelope):
    margin = min(
        program["lowV"] - envelope["minPotentialV"], envelope["maxPotentialV"] - program["highV"]
    )
    if margin <= program["peakV"]:
        raise ValueError("阻抗直流偏置叠加交流峰值超出实际参比电位保护范围")
    return envelope
