"""Raw electrode coordinates and protection for pulse and AC voltammetry."""

from voltlab.acquisition.checks import chrono_pulse, ft_scan, hmv_scan, integrated, pulse_scan
from voltlab.acquisition.decoders import pulse_clock
from voltlab.acquisition.decoders.adc import single, word

from .bench_impedance import integer, number

SCANS = frozenset(("dpv", "npv", "dnpv", "swv"))
TIMED = frozenset(k.lower() for k in chrono_pulse.SLOTS) | {"ipad"}
SINE = frozenset(("acv", "shacv"))
WAVES = SINE | {"ftacv"}
METHODS = SCANS | TIMED | WAVES | {"hmv"}
CONTROLS = ("pulse-scan", "pulse-time", "hydrodynamic")


def settings(row):
    tech = row["tech"]
    f = row["fields"]
    if tech not in SCANS or f.get("open1", "off") not in (("off", "on") if tech == "dnpv" else ("off",)):
        raise ValueError("只有 DNPV 支持基底开路")
    cfg = dict(
        method=tech.upper(),
        start_mv=float(number(f["ei"]) * 1000),
        end_mv=float(number(f["ef"]) * 1000),
        step_mv=integer(f["si"], "步长 mV"),
    )
    if tech != "npv":
        cfg["amplitude_mv"] = integer(f["amp"], "脉冲幅度 mV")
    if tech == "swv":
        cfg["frequency"] = float(number(f["freq"]))
    else:
        keys = (
            (("width1", "width_ms"), ("width2", "second_ms"))
            if tech == "dnpv"
            else (("width", "width_ms"),)
        )
        for field, key in (("period", "period_ms"), *keys):
            us = integer(number(f[field]) * 1_000_000, "脉冲时序 µs")
            cfg[key] = us // 1000 if us % 1000 == 0 else us / 1000
        cfg["sample_us"] = integer(number(f["sample"]) * 1_000_000, "采样窗 µs")
        if tech == "dnpv" and f["open1"] == "on":
            cfg["open1"] = True
    return cfg


def phases(row):
    f, tech = row["fields"], row["tech"]
    if f["open1"] not in ("on", "off") or f.get("open2", "off") not in ("on", "off"):
        raise ValueError("开路阶段须明确开启或关闭")
    if tech == "tpa":
        keys = ("e1", "e2", "e3")
        durations = ("t1", "t2", "t3")
    else:
        keys = ("clean", "e1", "e2")
        durations = ("cleanT", "t1", "t2")
        if tech == "ddpa":
            keys += ("clean2", "e3", "e4")
            durations += ("cleanT2", "t3", "t4")
    levels = tuple(float(number(f[k])) for k in keys)
    times = tuple(float(number(f[k])) for k in durations)
    step = float(number(f["incr"]) / 1000) if tech == "tpa" else 0.0
    stop = float(number(f["ef"])) if step else levels[-1]
    count = pulse_clock.third_count(levels[-1], stop, step) if step else integer(f["repeat"], "周期数")
    return chrono_pulse.Phases(
        tech.upper(),
        float(number(f["ei"])),
        levels,
        times,
        count,
        step if stop >= levels[-1] else -step,
        stop,
        number(f["qt"]) > 0,
        open1=f["open1"] == "on",
        open2=f.get("open2") == "on",
    )


def describe_timed(native, row):
    p = phases(row)
    requested = list(p.levels)
    programmed = [
        (int.from_bytes(native.request[4 + 2 * j : 6 + 2 * j], "little") - 32768) / 10000
        for j in range(len(requested))
    ]
    lo = chrono_pulse.connected(native)
    # Keep the connection transient and all encoded biases in the protection
    # envelope, even if the repeating method opens a phase.
    zero_repeat = [
        j for j, t in enumerate(p.seconds, 1) if t and single(t) < chrono_pulse.MIN_CONDITIONING
    ]
    opened = [
        j
        for j, flag in ((1, p.open1), (4, p.open2))
        if flag and p.seconds[j - 1] and j not in zero_repeat
    ]
    span = [lo, *requested, *programmed]
    if p.step:
        # The DAC increment is a signed 16.16 count of 0.1 mV units.
        delta = int.from_bytes(native.request[10:14], "little", signed=True) / 65536 / 10000
        span.extend([p.stop, programmed[-1] + delta * p.count])
    return dict(
        control="pulse-time",
        lowV=min(span),
        highV=max(span),
        connectedV=lo,
        requestedLevelsV=requested,
        levelsV=programmed,
        **({"openPhases": opened} if opened else {}),
        **({"zeroRepeatPhases": zero_repeat} if zero_repeat else {}),
        seconds=list(p.seconds),
        measured=[j + 1 for j in p.sampled],
        incrementMV=p.step * 1000,
        startV=p.levels[-1],
        endV=p.stop,
        channels=3 if p.method == "DPA" else len(p.sampled),
        words=len(p.sampled),
        hostEnd=True,
    )


def integration_levels(f):
    return tuple(float(number(f[key])) for key in ("ei", "peak", "ret", "stay", "ox", "red"))


def describe_integrated(native, row):
    requested = integration_levels(row["fields"])
    values = (*native.levels, *requested, *native.edges)
    return dict(
        control="pulse-time",
        lowV=min(values),
        highV=max(values),
        connectedV=chrono_pulse.connected(native),
        requestedLevelsV=list(requested),
        levelsV=list(native.levels),
        seconds=list(native.seconds),
        measured=[1, 2, 3, 4],
        integrationTicks=list(native.windows),
        integrationS=sum(native.windows) * integrated.TICK,
        incrementMV=0,
        startV=requested[0],
        endV=requested[-1],
        channels=1,
        words=3,
        frameBytes=8,
        hostEnd=True,
    )


def describe_fourier(native):
    p = native.grid
    low, high = native.extrema(0)
    return dict(
        control="pulse-scan",
        lowV=low,
        highV=high,
        startV=p.start,
        endV=p.end,
        pulseMV=p.amplitude * 1000,
        incrementMV=abs(p.increment) * 1000,
        channels=1,
        words=1,
        frameBytes=2,
        hostEnd=True,
        frequencyHz=p.frequency,
        clockHz=native.clock,
        segments=p.segments,
        periodPoints=p.points,
        outputBand=native.band,
        waveformId=native.identifier,
    )


def compile_adc(row, code, *, ratio):
    if row["tech"] == "hmv":
        return hmv_scan.encode(row["fields"], code, ratio)
    if row["tech"] == "ftacv":
        f = row["fields"]
        return ft_scan.encode(
            float(number(f["ei"])),
            float(number(f["ef"])),
            float(number(f["amp"]) / 1000),
            float(number(f["freq"])),
            integer(f["points"], "每周期点数"),
            integer(f["total"], "总点数"),
            integer(f["segments"], "扫描段数"),
            code,
            ratio,
        )
    if row["tech"] == "ipad":
        f = row["fields"]
        seconds = tuple(
            float(number(f[k])) for k in ("t1", "forward", "backward", "stayT", "oxT", "redT")
        )
        return integrated.encode(
            integration_levels(f), seconds, integer(f["repeat"], "重复次数"), code, ratio
        )
    if row["tech"] in SINE:
        return sine_plan(row["fields"], row["tech"], code, ratio)
    if row["tech"] in TIMED:
        return chrono_pulse.encode(phases(row), code, ratio)
    return pulse_scan.resolve(settings(row), code=code, monitored=number(row["fields"]["qt"]) > 0)


def describe(native, row):
    if row["tech"] == "hmv":
        return hmv_scan.describe(native)
    if row["tech"] == "ftacv":
        return describe_fourier(native)
    if row["tech"] == "ipad":
        return describe_integrated(native, row)
    if row["tech"] in SINE:
        return describe_sine(native)
    if row["tech"] in TIMED:
        return describe_timed(native, row)
    cfg = settings(row)
    a, b = cfg["start_mv"] / 1000, cfg["end_mv"] / 1000
    delta = cfg.get("amplitude_mv", 0) / 1000
    digital = (int.from_bytes(native.setup[9][0][4:6], "little") - 32768) / 10000
    shift = digital - a
    # Bound both polarities, the nominal trajectory and the quantized initial
    # trajectory. Do not interpret the plotted staircase as the whole waveform.
    lo = min(a, b) + min(shift, 0) - abs(delta)
    hi = max(a, b) + max(shift, 0) + abs(delta)
    clock = native.timing
    details = {}
    if row["tech"] == "swv":
        ticks = (65536 - clock.reload) * (12 if clock.prescale in (1, 3) else 1)
        half = ticks * (clock.factor or 1) / 1e8
        details.update(clockHz=0.5 / half, halfPeriodS=half)
    else:
        details.update(integrationUS=2 * (clock.low + 65536 * clock.high))
    return dict(
        **details,
        control="pulse-scan",
        lowV=lo,
        highV=hi,
        startV=a,
        endV=b,
        pulseMV=cfg.get("amplitude_mv", 0),
        incrementMV=cfg["step_mv"],
        channels=3 if row["tech"] == "swv" else 1,
        words=1 if row["tech"] == "npv" else 2,
        hostEnd=row["tech"] == "dnpv",
        **(
            dict(frameBytes=(1 if row["tech"] == "npv" else 2) * max(2, native.timing.mode))
            if native.timing.mode != 4
            else {}
        ),
        **(
            dict(correctedWindowUS=510)
            if row["tech"] in ("dpv", "npv") and cfg["sample_us"] == 510
            else {}
        ),
        **({"openPhases": [1]} if cfg.get("open1") else {}),
    )


def channel(native, row, coeff):
    t = native.timing
    method = row["tech"].upper()
    f = row["fields"]
    if method == "HMV":
        return native.channel(coeff)
    if method == "FTACV":
        return native.grid.channel(coeff)
    if row["tech"] in SINE or method == "IPAD":
        from voltlab.acquisition.decoders.pulse_adc import Pulse

        return Pulse(
            method,
            t.mode,
            t.count,
            10.0,
            coeff["zero"],
            coeff["gain"],
            single(10 * single(0.98)),
            t.interval,
            "anodic",
            single(float(f["sens"])),
            divider=t.low,
            cycles=native.groups if row["tech"] in SINE else None,
        )
    return pulse_scan.ScanInput(
        method=method,
        mode=t.mode,
        length=t.count,
        full_scale=10.0,
        adc_zero=coeff["zero"],
        adc_gain=coeff["gain"],
        overflow_at=single(10 * single(0.98)),
        interval=t.interval,
        positive="anodic",
        sensitivity=single(float(f["sens"])),
        divider=1 if method == "SWV" and t.mode < 3 else t.low + 65536 * t.high,
        divisors=phases(row).divisors if row["tech"] in TIMED else (),
        pulse=single(float(f["amp"]) / 1000) if method == "DPV" else None,
    )


def divisor_for(spec, i):
    if spec.method == "IPAD" and i < 2:
        return 1
    if spec.method.lower() in SINE:
        return spec.divider * (spec.cycles >> 2) if i < 4 else 1
    return spec.divisors[i] if spec.divisors else spec.divider


def currents(spec, point):
    # DPV cancels the ADC zero in the native difference. Checking only that
    # difference would miss two equal, excessive currents at the electrodes.
    volts = point.volts
    if spec.method == "HMV":
        # A small difference alone cannot rule out a DC overload.
        volts = tuple(
            single(spec.offset(c, single(spec.divider), single(spec.adc_zero)) / single(spec.adc_gain))
            for c in point.counts[:2]
        )
    if spec.method in ("DPV", "IPAD") or spec.method.lower() in SINE:
        # The four quantities used by the native lock-in arithmetic
        # contain a factor of 1/4. Bound the actual phase means instead.
        volts = tuple(
            single(
                spec.offset(c, single(divisor_for(spec, i)), single(spec.adc_zero))
                / single(spec.adc_gain)
            )
            for i, c in enumerate(point.counts)
        )
    if spec.method == "FTACV":
        return point.values, volts
    return tuple(single(v * point.sensitivity) for v in volts), volts


def checked_point(spec, raw, index, limit):
    from math import isfinite

    point = spec.sample(raw, index, 0)
    amps, volts = currents(spec, point)
    if spec.method == "IPAD" and point.counts[0] < point.counts[1]:
        raise ValueError("IPAD 过载检测高低读数次序不符")
    if (
        point.overflow
        or any(not isfinite(v) or abs(v) >= spec.overflow_at for v in volts)
        or any(not isfinite(a) or abs(a) >= limit for a in amps)
    ):
        raise ValueError("脉冲采样分量达到电流或量程限值")
    return point, amps


def collect(link, spec, received, cancel, limit):
    from voltlab.acquisition import ocpt_run

    series = link.trace["series"]
    series["conversions"] = 0

    def accept(raw, elapsed):
        index = series["received"]
        try:
            checked_point(spec, raw, index, limit)
        except ValueError:
            series["rejected"] = dict(raw_hex=raw.hex(), elapsed_s=elapsed, index=index + 1)
            raise
        received(raw, elapsed)
        series["conversions"] += 2 if spec.method == "HMV" else len(spec.widths)

    def inspect_partial(fragment, prior, elapsed):
        end = 0
        for i, width in enumerate(spec.widths):
            end += width
            if not prior < end <= len(fragment):
                continue
            divisor = divisor_for(spec, i)
            part = fragment[end - width : end]
            count = (
                single(int.from_bytes(part, "little"))
                if spec.method.lower() in SINE and 1 <= i <= 3
                else word(part)
            )
            v = single(spec.offset(count, single(divisor), single(spec.adc_zero)) / single(spec.adc_gain))
            amps = single(v * spec.sensitivity)
            if (
                int.from_bytes(part, "little") > 65535 * divisor
                or not abs(v) < spec.overflow_at
                or not abs(amps) < limit
            ):
                series["rejected"] = dict(
                    raw_hex=fragment.hex(),
                    component=i + 1,
                    elapsed_s=elapsed,
                    index=series["received"] + 1,
                )
                raise ValueError("脉冲分量达到电流或量程限值，已停止后续采样")

    return ocpt_run._collect(
        link, spec, accept, cancel, retain_rejected=True, inspect_partial=inspect_partial
    )


def sine_plan(f, method, code, ratio):
    from voltlab.acquisition.checks import sine

    if f["auto"] not in ("on", "off"):
        raise ValueError("请选择有效的交流量程设置")
    params = sine.Parameters(
        method.upper(),
        float(number(f["ei"])),
        float(number(f["ef"])),
        float(number(f["si"]) / 1000),
        float(number(f["amp"]) / 1000),
        float(number(f["freq"])),
        float(number(f["period"])),
        code,
        automatic=f["auto"] == "on",
        bias=f["bias"],
    )
    return sine.encode(params, ratio)


def describe_sine(native):
    p = native.parameters
    lo, hi = native.extrema(0)
    return dict(
        control="pulse-scan",
        lowV=lo,
        highV=hi,
        startV=p.start,
        endV=p.stop,
        pulseMV=p.amplitude * 1000,
        incrementMV=p.step * 1000,
        channels=3,
        words=6,
        hostEnd=True,
        frameBytes=24,
        frequencyHz=p.frequency,
        clockHz=native.effective,
        averagedCycles=native.timing.low,
        cycles=native.cycles,
        outputBand=native.band,
        waveformId=native.identifier,
        **(dict(currentBias=native.compensated, currentBiasMode=p.bias) if p.bias != "off" else {}),
    )
