"""Initial potential hold for external amperometry and linear sweeps.

The 21.02 monitored hold reasserts the two initial DAC words, clears
auxiliary bias and selects the monitoring filter before reading slot 7.
The readbacks never enter the scan, measurement clock or cumulative charge.
"""

from dataclasses import replace
from math import isfinite
from struct import Struct
from time import perf_counter, sleep

from ..decoders.adc import offset_voltage, single, word
from ..decoders.paired_adc import is_paired_sweep
from ..requests import packet
from .common import VERTEX_CURRENT as VERTEX

AUX_ZERO = packet(5, 32768, 0)
CURRENT = packet(7, 0, 9999)
# Host elapsed ms and a lossless uint32 ADC word. Avoid millions of Python
# objects in the trace for a long rest. The raw values are saved separately
# from the acquisition columns.
_READING = Struct("<II")
_PERIOD = 0.02
_TIMEOUT = 0.55


def prepare(program, seconds):
    if not isfinite(seconds) or not 0 <= seconds <= 100_000:
        raise ValueError("静置时间超出设计范围")
    if not seconds:
        return program
    setup = program.setup
    # STEP repeats the connected DAC pair. Automatic sweeps have a third
    # filter *after* the hold and must keep its position.
    timed = int.from_bytes(program.request[:2], "little") in (69, 70, 71, 85)
    step = timed or int.from_bytes(program.request[:2], "little") in (72, 81, 82)
    # Slots 69–71 and 85 use a calibrated startup check, then a distinct
    # connected DAC pair. Quiet monitoring reasserts the connected pair.
    slot = int.from_bytes(program.request[:2], "little")
    if slot == 82:
        from .step_levels import check_pair, switch_index

        check_pair(program)
        connected_at = switch_index(setup)
    sine = slot in (21, 24)
    pair = slot == 13 and is_paired_sweep(program.timing.mode)
    at = (
        connected_at
        if slot == 82
        else 21
        if slot == 21
        else 19
        if step or sine
        else 18
        if slot == 51 or pair
        else 17
    )
    initial = setup[at - 2 : at] if timed or slot == 82 else setup[9:11]
    if (
        len(setup)
        not in (
            (26,)
            if slot == 21
            else (24 - int(program.timing.mode == 1),)
            if sine
            else (at + 2,)
            if step
            else (20,)
            if slot == 51
            else (20, 22)
            if pair
            else (19, 20)
        )
        or slot == 21
        and setup[19:21] != initial
        or sine
        and [p[0] for p, _ in setup[17:19]] != [74, 67]
        or [int.from_bytes(setup[i][0][:2], "little") for i in (9, 10, 16, at, at + 1)]
        != [3, 4, 34, 6, 6]
        or step
        and [pkt[0] for pkt, _ in setup[at - 2 : at]] != [3, 4]
        or step
        and not timed
        and setup[at - 2 : at] != initial
    ):
        raise ValueError("当前静置前后的电位或滤波设置不匹配")
    monitor_filter = (setup[at][0][:-2] + (5).to_bytes(2, "little"), 100)
    return replace(
        program, setup=(*setup[: at + 1], *initial, (AUX_ZERO, 2), monitor_filter, *setup[at + 1 :])
    )


def hold_voltage(program, ratio):
    """The standalone bias uses slots 3 and 4, without slot 26's fine trim."""
    from .native_adc import timed_setpoint

    request = program.request
    if any(
        program.setup[index][0] != packet(slot, int.from_bytes(request[pos : pos + 2], "little"))
        for index, slot, pos in ((18, 3, 4), (19, 4, 6))
    ):
        raise ValueError("静置设置与定时采集的起始电位不一致")
    return timed_setpoint(replace(program, request=request[:8] + bytes(2) + request[10:]), ratio)


def current(raw, spec, *, vertex_sensitivity=None):
    divisor = 9999 if vertex_sensitivity is None else 50000
    if len(raw) != 4 or int.from_bytes(raw, "little") > 65535 * divisor:
        raise ValueError("静置电流原码超出 ADC 累积范围")
    # Slot 7 reads channel 1 at the initial range. Mode 14 will only switch
    # ranges after slot 13. Its initial relay is 3, independent of UI sens.
    sens = single(0.001) if spec.mode == 14 else spec.sensitivity
    if spec.method == "ACV" and spec.mode == 1:
        # SHACV keeps the configured quiet range until slot 120.
        sens = single(1e-5)
    if vertex_sensitivity is None:
        v = offset_voltage(word(raw), 9999, 10.0, 0.0)
        centered = single(v - single(spec.adc_zero))
    else:
        # 0x71EC58 keeps the quotient extended until subtracting ADC zero.
        sens = vertex_sensitivity
        centered = offset_voltage(word(raw), divisor, 10.0, single(spec.adc_zero))
    corrected = single(centered / single(spec.adc_gain))
    amps = single(corrected * sens)
    if not isfinite(amps) or abs(corrected) >= spec.overflow_at:
        raise ValueError("静置电流超出启动量程")
    return amps


def monitor(link, spec, seconds, limit, cancel, progress, *, vertex_sensitivity=None):
    vertex = vertex_sensitivity is not None
    request = VERTEX if vertex else CURRENT
    start = perf_counter()
    readings = bytearray()
    phase = link.trace["vertex" if vertex else "quiet"] = dict(
        requested_s=seconds, state="error", count=0, peak_abs_A=0.0, request_hex=request.hex()
    )
    first = len(link.steps)
    next_read = start
    try:
        if progress:
            progress(seconds, None)
        while True:
            if cancel():
                phase["state"] = "cancelled"
                return False
            now = perf_counter()
            elapsed = now - start
            if now - next_read > _TIMEOUT:
                raise IOError("静置期间电流监测超时，已停止")
            if phase["count"] and elapsed >= seconds:
                phase["state"] = "complete"
                return True
            if now < next_read:
                sleep(min(0.01, next_read - now, seconds - elapsed))
                continue
            next_read = now + _PERIOD
            try:
                raw = link.request(request, size=4, wait_ms=1, timeout=_TIMEOUT)
            except OSError:
                if len(link.steps) > first:
                    phase["partial_hex"] = link.steps[-1].get("reply_hex", "")
                raise
            if len(link.steps) > first + 1:
                # Collapse consecutive successful identical reads only. Keep
                # the original failed transaction intact on any link error.
                previous = link.steps[first]
                previous["repeat"] = previous.get("repeat", 1) + 1
                link.steps.pop()
            readings.extend(_READING.pack(int(1000 * elapsed), int.from_bytes(raw, "little")))
            phase["count"] += 1
            value = current(raw, spec, vertex_sensitivity=vertex_sensitivity)
            phase["peak_abs_A"] = max(phase["peak_abs_A"], abs(value))
            if abs(value) >= limit:
                if vertex:
                    raise IOError("折返停留电流达到保护限值，未启动返程")
                raise IOError("静置阶段电流达到保护限值，未启动正式采集")
            if progress:
                progress(max(0.0, seconds - (perf_counter() - start)), value)
    finally:
        phase.update(elapsed_s=perf_counter() - start, readings_ms_adc_le=readings.hex())
        if progress:
            progress(None, None)


def verify(phase, seconds, spec, limit, *, vertex_sensitivity=None, cancelled=False):
    """Recalculate actual protection readings before allowing the next step."""
    if not seconds:
        if phase is not None:
            raise ValueError("未计划静置却存在静置读数")
        return
    if (
        not isinstance(phase, dict)
        or phase.get("request_hex") != (VERTEX if vertex_sensitivity is not None else CURRENT).hex()
        or phase.get("state") != ("cancelled" if cancelled else "complete")
        or phase.get("requested_s") != seconds
        or not isfinite(phase.get("elapsed_s", -1))
        or phase.get("elapsed_s", -1) < (0 if cancelled else seconds)
        or type(phase.get("count")) is not int
        or phase["count"] < (0 if cancelled else 1)
        or phase.get("partial_hex")
    ):
        raise ValueError("静置阶段缺少完整的保护核对记录")
    raw = bytes.fromhex(phase["readings_ms_adc_le"])
    if len(raw) != phase["count"] * _READING.size:
        raise ValueError("静置记录与保护次数不符")
    previous, peak = -1, 0.0
    max_gap_ms = round((_PERIOD + _TIMEOUT) * 1000) + 1
    for ms, code in _READING.iter_unpack(raw):
        amps = current(code.to_bytes(4, "little"), spec, vertex_sensitivity=vertex_sensitivity)
        if (
            not previous < ms <= phase["elapsed_s"] * 1000
            or ms - previous > max_gap_ms
            or abs(amps) >= limit
        ):
            raise ValueError("静置时序或电流限值不符")
        previous = ms
        peak = max(peak, abs(amps))
    if not cancelled and seconds * 1000 - previous > max_gap_ms:
        raise ValueError("静置末段缺少电流保护记录")
    if peak != phase["peak_abs_A"]:
        raise ValueError("静置电流原码与峰值不符")
