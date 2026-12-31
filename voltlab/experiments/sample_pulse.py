"""Raw electrode coordinates for fixed-sensitivity pulse voltammetry."""

from voltlab.acquisition.checks import pulse_scan
from voltlab.acquisition.decoders.adc import single

from .bench_impedance import integer, number

METHODS = frozenset(("dpv", "npv", "dnpv", "swv"))


def settings(row):
    tech = row["tech"]
    f = row["fields"]
    if tech not in METHODS or f.get("open1", "off") != "off":
        raise ValueError("首阶段开路的双脉冲请求尚未核对")
    cfg = dict(
        method=tech.upper(),
        start_mv=float(number(f["ei"]) * 1000),
        end_mv=float(number(f["ef"]) * 1000),
        step_mv=integer(f["si"], "步长 mV"),
    )
    if tech != "npv":
        cfg["amplitude_mv"] = integer(f["amp"], "脉冲幅度 mV")
    if tech == "swv":
        cfg["frequency"] = integer(f["freq"], "方波频率 Hz")
    else:
        cfg.update(
            period_ms=integer(number(f["period"]) * 1000, "周期 ms"),
            width_ms=integer(number(f["width1" if tech == "dnpv" else "width"]) * 1000, "脉宽 ms"),
            sample_us=integer(number(f["sample"]) * 1_000_000, "采样窗 µs"),
        )
        if tech == "dnpv":
            cfg["second_ms"] = integer(number(f["width2"]) * 1000, "第二脉宽 ms")
    return cfg


def compile_adc(row, code):
    return pulse_scan.resolve(settings(row), code=code, monitored=number(row["fields"]["qt"]) > 0)


def describe(native, row):
    cfg = settings(row)
    a, b = cfg["start_mv"] / 1000, cfg["end_mv"] / 1000
    delta = cfg.get("amplitude_mv", 0) / 1000
    digital = (int.from_bytes(native.setup[9][0][4:6], "little") - 32768) / 10000
    shift = digital - a
    # Bound both polarities, the nominal trajectory and the quantized initial
    # trajectory. Do not interpret the plotted staircase as the whole waveform.
    lo = min(a, b) + min(shift, 0) - abs(delta)
    hi = max(a, b) + max(shift, 0) + abs(delta)
    return dict(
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
    )


def channel(native, row, coeff):
    t = native.timing
    method = row["tech"].upper()
    f = row["fields"]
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
        divider=t.low,
        pulse=single(float(f["amp"]) / 1000) if method == "DPV" else None,
    )


def currents(spec, point):
    # DPV cancels the ADC zero in the native difference. Checking only that
    # difference would miss two equal, excessive currents at the electrodes.
    volts = point.volts
    if spec.method == "DPV":
        volts = tuple(
            single(spec.offset(c, single(spec.divider), single(spec.adc_zero)) / single(spec.adc_gain))
            for c in point.counts
        )
    return tuple(single(v * point.sensitivity) for v in volts), volts


def checked_point(spec, raw, index, limit):
    from math import isfinite

    point = spec.sample(raw, index, 0)
    amps, volts = currents(spec, point)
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
        series["conversions"] += len(spec.widths)

    return ocpt_run._collect(link, spec, accept, cancel, retain_rejected=True)
