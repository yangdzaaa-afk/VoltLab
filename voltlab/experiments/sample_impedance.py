"""Compile the editor's physical impedance settings independently of any load."""

from math import sqrt

from voltlab.acquisition.checks import fixed_fft, frequency, impedance_bias, impt_clock, spectral
from voltlab.data import impedance_bands as bands
from voltlab.data.impedance_program import legacy_biases

from .bench_impedance import impedance, integer, number

METHODS = frozenset(("eis", "impe", "impt"))


def sweep_code(fields):
    code = bands.sensitivity_codes(fields["sens"])
    if fields["auto"] == "on" and code != 4:
        raise ValueError("自动扫频不采用手动灵敏度，请关闭自动选档或恢复默认量程字段")
    return code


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
        averaging=frequency.Averaging(
            bands.parse("avgHigh", fields["avgHigh"]),
            bands.parse("avgLow", fields["avgLow"]),
            *(integer(fields[f"n{j}"], f"低频第 {j} 档周期数") for j in range(1, 6)),
        ),
    )


def band_settings(plan):
    """The original band is retained even for a bin rounded across an edge."""
    a = plan.averaging
    rows = [
        dict(density=n, average=v, points=0)
        for n, v in zip(
            bands.expand(plan.density, 11),
            (*bands.expand(a.high, 3), *bands.expand(a.low, 3), *a[2:]),
            strict=True,
        )
    ]
    if plan.banded:
        for band, code in zip(rows, plan.range_code, strict=True):
            band.update(rangeCode=code, sensitivityAV=10.0**-code)
    for tone in plan.tones:
        row = rows[frequency.receiver_band(tone)]
        row["points"] += 1
        if tone.integrated:
            row["multiplier"] = tone.multiplier
        else:
            row["accumulations"] = tone.divider
    return rows


def averaging(plan):
    a = plan.averaging
    if plan.banded or any(isinstance(x, tuple) for x in (plan.density, a.high, a.low)):
        return dict(bandSettings=band_settings(plan))
    if a == frequency.Averaging() and plan.low >= 0.1:
        return {}
    tones = plan.tones
    split = any(not t.integrated and not t.interleaved for t in tones)
    mid = any(t.interleaved for t in tones)
    return dict(
        averaging=dict(
            high=a.high,
            low=a.low,
            subHz=a.sub_hz,
            **(
                {
                    "lowerCycles": [
                        n if any(t.integrated and t.decade == band for t in tones) else None
                        for band, n in enumerate(a[3:], 4)
                    ]
                }
                if plan.low < 0.1
                else {}
            ),
            splitCount=a.split if split else None,
            interleavedCount=a.interleaved if mid else None,
            phaseFactor=a.low if any(t.integrated and t.decade < 3 for t in tones) else None,
            phaseCycles=a.sub_hz if any(t.integrated and t.decade == 3 for t in tones) else None,
            maxInterleavedSeconds=frequency.MID_N * a.interleaved / 5000 if mid else 0.0,
        )
    )


def synchronization(plan):
    if plan.adaptive:
        tuned = [plan.clock(i, 8) for i in range(plan.count)]
        return dict(
            adaptiveGrid=True,
            lineFrequencyHz=plan.line_hz,
            nominalFrequencyHz=[t.frequency for t in plan.tones],
            integrationCycles=[t.cycles if t.integrated else None for t in plan.tones],
            synchronizedHz=[t.frequency for t in tuned],
            synchronizedSynthHz=[t.synthesized for t in tuned],
            synchronizedCycles=[t.cycles if t.integrated else None for t in tuned],
        )
    if plan.low >= 100 or all(plan.code_for(t) <= 7 for t in plan.tones):
        return {}
    return dict(
        lineFrequencyHz=plan.line_hz,
        nominalFrequencyHz=[
            (t.nominal or t.frequency) if t.integrated else t.frequency for t in plan.tones
        ],
        integrationCycles=[t.cycles if t.integrated else None for t in plan.tones],
    )


def resolve(audit):
    row = audit["operationalPlan"]
    tech, fields = row["tech"], row["fields"]
    seconds = number(fields["qt"])
    if not 0 <= seconds <= 100_000:
        raise ValueError("阻抗起始电位静置超出原厂范围")
    if fields["auto"] not in ("on", "off"):
        raise ValueError("请明确自动量程设置")
    cfg = impedance(tech, fields, external=True, sample=True)
    method = cfg["method"]
    start = float(fields["ei"])
    amp = float(fields["amp"])
    automatic = fields["auto"] == "on"
    timed = method == "IMPT"
    details = dict(quietSeconds=float(seconds), quietSensitivityAV=0.001) if seconds else {}
    dc = [start]
    if method == "IMP":
        plan = sweep(fields, cfg)
        details.update(
            synchronization(plan),
            **averaging(plan),
            **plan.drive_guard(),
            excitationBands=plan.excitation_bands(),
        )
        tones = plan.tones
        phase = [t for t in tones if t.integrated]
        if phase:
            if plan.adaptive:
                phase.extend(plan.clock(i, 8) for i, t in enumerate(tones) if t.integrated)
            details["longestIntegrationS"] = max(t.cycles / t.synthesized for t in phase)
        details.update(
            frequencyHz=[tone.frequency for tone in tones],
            synthesizedHz=[tone.synthesized for tone in tones],
            windowBytes=[tone.size for tone in tones],
            slots=[53 if tone.integrated else 100 if tone.interleaved else 99 for tone in tones],
            nominalPoints=audit["nominalPoints"],
        )
    else:
        hz, code = cfg["frequency"], cfg.get("range_code", 4)
        phase = cfg.get("phase")
        rx = phase.clock(code) if phase else fixed_fft.receiver(method, hz)
        kwargs = dict(
            amplitude_mv=amp, start_mv=start * 1000, range_code=code, automatic=automatic, phase=phase
        )
        if timed:
            spacing, duration = cfg["spacing_ms"], cfg["duration_ms"]
            windows, elapsed = impt_clock.bounds(
                spacing,
                duration,
                interleaved=rx.interleaved,
                phase_ms=phase.window_ms if phase else None,
                paged=True,
            )
            paged = elapsed > impt_clock.STREAM_MS
            plan = spectral.Timed(method, hz, windows, 0, True, spacing, duration, paged=paged, **kwargs)
            if paged:
                details["windowJournal"] = True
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
                raise ValueError("超出本机单次阻抗原始窗容量，未改动步长")
            plan = spectral.Check(method, hz, len(dc), step, cfg["up"], target_mv=stop * 1000, **kwargs)
            if list(plan.positions()) != dc:
                raise ValueError("原厂偏置序列不一致")
            details.update(finalPotentialV=dc[-1], stepMV=step, nominalPoints=audit["nominalPoints"])
        details.update(
            frequencyHz=[hz],
            synthesizedHz=[rx.synthesized],
            initialRangeCode=code,
            voltageGain=plan.ac.gain,
            windowBytes=rx.size,
        )
        if phase:
            details.update(phase.options(code), phaseBand=plan.ac.band, tableId=plan.ac.identifier)
        else:
            details["excitationWord"] = plan.ac.word
        if rx.interleaved or hz >= 10000:
            details.update(
                adcSpanV=rx.span, samplesPerChannel=rx.n, adcTicks=rx.ticks, analysisHz=rx.frequency
            )
    details.update(
        impedance_bias.options(
            fields, plan.tones if method == "IMP" else (plan.receiver,), sweep=method == "IMP"
        )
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
            sensitivityAV=None if method == "IMP" and plan.banded else float(fields["sens"]),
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
    if margin <= max(program["peakV"], program.get("driveGuardV", 0)):
        raise ValueError("阻抗直流偏置叠加交流峰值超出实际参比电位保护范围")
    return envelope
