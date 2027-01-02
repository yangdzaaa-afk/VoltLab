"""LSV 21.02 control 1114. Preserve direction and span around a fresh OCP.

The entries define a template, not two offsets from OCP. The actual origin
is unknown until the same connection has completed a calibrated spot read.
"""

from voltlab.acquisition import chi660, spot
from voltlab.acquisition.calibration import converter_fields
from voltlab.acquisition.checks import step_levels
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.ocpt_run import _packet

from .bench_impedance import number


def bounds(fields, potential):
    # 0x705B5C–0x705C86. Subtract the original binary32 limits and
    # store the width before computing the two centered binary32 levels.
    a, b = single(float(fields["ei"])), single(float(fields["ef"]))
    half = single(b - a) / 2
    return single(potential - half), single(potential + half)


def measure(link):
    trace = link.trace
    trace["series"] = dict(load="sample", input_only=True, state="lsv_center", received=0)
    trace["exit_sequence"] = "pending"
    result = spot.measure(link, expected_profile=0)
    trace["lsv_center"] = result
    return result["ratio"], link.calibration["rows"]


def compile_sweep(raw, program, trace, envelope):
    """Bind both levels, rechecking the actual startup and DAC waveform."""
    from .native_program import adc

    sample = trace["lsv_center"]
    fields = raw["fields"]
    start, end = bounds(fields, sample["potential_V"])
    delta = number(fields["ef"]) - number(fields["ei"])
    if sample["near_limit"] or (end - start) * float(delta) <= 0:
        raise ValueError("开路读数接近满量程或扫描方向异常，未启用输出")

    def check(*levels):
        if not all(
            -10 <= v <= 10 and envelope["minPotentialV"] <= v <= envelope["maxPotentialV"] for v in levels
        ):
            raise ValueError("开路电位居中后的扫描端点超出保护范围，未启用输出")

    check(start, end)
    native = adc(raw, ratio=trace["ratio"], centered=(start, end))
    t = native.timing
    if (t.count, t.mode, native.reads, t.interval) != (
        program["points"],
        program["mode"],
        program["conversions"],
        program["interval"],
    ):
        raise ValueError("开路电位居中后采样窗或档位改变，未启用输出")
    encoded = step_levels.sweep_levels(native, trace["ratio"], envelope)
    first = step_levels.startup(native, trace["ratio"])
    # A single-DAC scan has no extra scan_levels block in older receipts.
    # Its quantized endpoint still needs the same independent check.
    initial = encoded.get("scanStartV", first)
    check(first, initial, initial + float(delta))
    return native, dict(fields, ei=start, ef=end)


def verify(trace):
    """Reconstruct the spot reading and its calibration from the actual replies."""
    packets = (
        _packet(120, 3),
        chi660.RATIO_QUERY,
        chi660.ADC_PREFIX_QUERY,
        chi660.ADC_RECORD_QUERY,
        _packet(11, 32768),
        _packet(6, 3, 0, 3),
        chi660.PROFILE_QUERY,
        _packet(93, 0),
        _packet(91, 1),
        _packet(92, 1),
        _packet(48),
        _packet(7, 9, 50000),
        _packet(92, 0),
        _packet(91, 0),
        _packet(47),
    )
    steps = trace["steps"][: len(packets)]
    if len(steps) != len(packets) or any(
        step.get("complete") is not True
        or step.get("request_hex") != pkt.hex()
        or step.get("slot") != pkt[0]
        or step.get("repeat", 1) != 1
        for step, pkt in zip(steps, packets, strict=True)
    ):
        raise ValueError("LSV 开路测量及退出步骤不完整")

    def reply(i):
        return bytes.fromhex(steps[i].get("reply_hex", ""))

    ratio = chi660.ratio_value(reply(1))
    cal = converter_fields(reply(2), reply(3))
    measured = dict(profile=0, ratio=ratio, **spot.reading(reply(11), cal["rows"][0]))
    if (
        reply(6) != b"\x00"
        or cal != trace["calibration"]
        or ratio != trace["ratio"]
        or measured != trace.get("lsv_center")
    ):
        raise ValueError("LSV 开路电位、量程或标定与原码不符")
    return len(packets)
