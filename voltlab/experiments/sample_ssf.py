"""Independent timed and scanning SSF phases for ordinary external measurements."""

from dataclasses import asdict

from voltlab.acquisition.checks import ssf_scan
from voltlab.acquisition.decoders.adc import single, word
from voltlab.acquisition.decoders.charge_adc import volts

from .step_values import steps

CONTROL = "sweep-step"


def compile_adc(row, code):
    f = row["fields"]
    inc = float(f["si"])
    if not inc.is_integer():
        raise ValueError("SSF 扫描增量需要整 mV")
    if f.get("aux", "off") not in ("on", "off"):
        raise ValueError("请核对 SSF 的同步辅助输入")
    return ssf_scan.encode(
        float(f["ei"]),
        steps(f["sequence"], 5, 6),
        float(f["dt"]),
        int(inc),
        code,
        auxiliary=f.get("aux") == "on",
    )


def describe(native, row):
    targets = [native.initial, float(row["fields"]["ei"])]
    for start, end, _, hold, _ in steps(row["fields"]["sequence"], 5, 6):
        targets.extend((start, end, hold))
    for p in native.parts:
        targets.extend((p.programmed, p.programmed + p.delta * p.count))
    return dict(
        control=CONTROL,
        lowV=min(targets),
        highV=max(targets),
        hostEnd=False,
        segments=[asdict(p) for p in native.parts],
        conversionsTotal=native.conversions,
        deferredSegments=native.deferred,
        acquisitionSeconds=sum(p.count * p.interval for p in native.parts),
    )


def conversions(scan, count):
    total = 0
    for p in scan.parts:
        used = min(count, p.count)
        total += used * p.reads * (1 + scan.auxiliary)
        count -= used
    return total


def check_frame(frame, raw, prior, limit):
    width = frame.widths[0]
    for j in range(prior // width, len(raw) // width):
        part = raw[j * width : (j + 1) * width]
        aux = frame.dual and j % 2 == 1
        span, zero, gain = (
            (frame.second_scale, frame.second_zero, frame.second_gain)
            if aux
            else (frame.full_scale, frame.adc_zero, frame.adc_gain)
        )
        integer = int.from_bytes(part, "little")
        level = volts(word(part), frame.divider, span, zero, gain)
        # Large sums lose low bits in the host's floating representation.
        # Guard both forms, including the first word of an interrupted pair.
        middle = 32768 * frame.divider
        exact = ((integer - middle) * span / middle - zero) / gain
        overflow = integer > 65535 * frame.divider or max(abs(level), abs(exact)) >= frame.overflow_at
        if aux:
            if overflow:
                raise ValueError(f"第 {j // 2 + 1} 组辅助电压原码或标定读数超出量程")
        elif (
            overflow
            or max(abs(single(level * frame.sensitivity)), abs(exact * frame.sensitivity)) >= limit
        ):
            raise ValueError(f"第 {j + 1} 个转换超出量程或电流保护限值")


def collect(link, spec, received, cancel, limit):
    from voltlab.acquisition import ocpt_run

    series = link.trace["series"]
    series["conversions"] = 0

    def guard(raw, prior, elapsed):
        index = series["received"]
        frame, _ = spec.at(index)
        try:
            check_frame(frame, raw, prior, limit)
        except ValueError as exc:
            series["rejected"] = dict(raw_hex=raw.hex(), elapsed_s=elapsed, index=index + 1)
            raise ValueError(f"SSF 第 {index + 1} 点{exc}") from exc

    def accept(raw, elapsed):
        frame, _ = spec.at(series["received"])
        guard(raw, 0, elapsed)
        received(raw, elapsed)
        series["conversions"] += len(frame.widths)

    return ocpt_run._collect(link, spec, accept, cancel, retain_rejected=True, inspect_partial=guard)
