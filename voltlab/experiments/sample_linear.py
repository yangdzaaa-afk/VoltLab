"""SCV and Tafel on the user's reference scale, independent of the acceptance load."""

from hashlib import sha256

from voltlab.acquisition.checks import linear_adc
from voltlab.acquisition.decoders.adc import single, sweep
from voltlab.acquisition.decoders.scan_axis import staircase

from .bench_impedance import integer, number

METHODS = frozenset(("scv", "tafel"))
CONTROL = "linear-scan"


def compile_adc(row, code):
    f = row["fields"]
    method = row["tech"].upper()
    if f.get("auto", "off") not in ("on", "off"):
        raise ValueError("请核对自动量程选择")
    p = linear_adc.Parameters(
        method,
        float(number(f["ei"])),
        float(number(f["ef"])),
        float(number(f["si"]) / 1000),
        integer(f["segments"], "段数"),
        code,
        period=float(number(f.get("period", 0))),
        sample=float(number(f.get("sample", 0))),
        rate_uv_s=integer(number(f.get("slow", 0)) * 1000, "Tafel 扫速（µV/s）"),
        automatic=f.get("auto") == "on",
        hold=float(number(f.get("hold", 0))),
    )
    return linear_adc.encode(p)


def describe(native):
    p = native.parameters
    per = native.timing.count // p.legs
    start = (int.from_bytes(native.request[4:6], "little") - 32768) / 10000
    sign = 1 if p.end > p.start else -1
    if p.method == "SCV":
        # The signed 16.16 increments truncate independently. Check both
        # extreme pairs, including drift over repeated cycles.
        def increment(off):
            lo = int.from_bytes(native.request[off : off + 2], "little")
            hi = int.from_bytes(native.request[off + 2 : off + 4], "little", signed=True)
            return (hi + lo / 65536) / 10000

        positive, negative = increment(10), increment(14)
        delta = positive if sign > 0 else negative
        excursion = delta * per
        drift = (positive + negative) * per
        levels = [
            start,
            start + excursion,
            start + (p.legs // 2) * drift,
            start + excursion + ((p.legs - 1) // 2) * drift,
        ]
        extra = dict(periodS=p.period, sampleWindowS=p.sample)
        if p.period > 50:
            t = native.timing
            extra.update(
                timerPeriodS=linear_adc.staircase_clock(p.period),
                effectiveSampleWindowS=(t.low + 65536 * t.high) / 500_000,
                sampleWindowLimited=p.sample > linear_adc.MAX_STAIR_WINDOW,
            )
    else:
        levels = [start, start + sign * per / 1000]
        extra = dict(vertexHoldS=p.hold, returnRangeFromLast=bool(p.automatic and native.turnaround))
        if native.turnaround:
            reset = (int.from_bytes(native.turnaround[0][0][4:6], "little") - 32768) / 10000
            levels.extend((reset, reset - sign * per / 1000))
            extra["turnSetpointV"] = reset
            if not p.automatic:
                extra["returnRequestSha256"] = sha256(native.turnaround[-1][0]).hexdigest()
    if min(levels) < -3.2768 - 1e-12 or max(levels) > 3.2767 + 1e-12:
        raise ValueError("扫描转折时数字电位将超出单 DAC 范围")
    return dict(
        control=CONTROL,
        segments=p.legs,
        pointsPerLeg=per,
        lowV=min(p.start, p.end, *levels),
        highV=max(p.start, p.end, *levels),
        hostEnd=p.method == "TAFEL",
        **extra,
    )


def coordinates(spec, f, bounds):
    """Provide the raw x axis, the size of the first segment and subsequent segments."""
    if spec.method not in ("SCV", "TAFEL"):
        start, lo, hi, up = bounds
        return (
            sweep(spec, *bounds),
            round(((hi - start) if up else (start - lo)) / spec.step),
            round((hi - lo) / spec.step),
        )
    a, b = float(f["ei"]), float(f["ef"])
    legs = int(number(f["segments"]))
    per = spec.length // legs
    if spec.method == "SCV":
        axis = staircase(spec, dict(start=a, stop=b, increment=float(number(f["si"]) / 1000), legs=legs))
    else:

        def tafel():
            inc = single(0.001 if b > a else -0.001)
            for j in range(legs):
                pos = single(a if j == 0 else b)
                for _ in range(per):
                    yield pos
                    pos = single(pos + inc)
                inc = -inc

        axis = tafel()
    return axis, per, per
