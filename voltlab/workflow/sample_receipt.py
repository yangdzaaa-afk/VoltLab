"""Validate a saved sample against its own approved step before another output."""

import json
from dataclasses import asdict
from hashlib import sha256

from voltlab.acquisition import trailer
from voltlab.acquisition.checks import quiet, step_levels
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.paired_adc import (
    VOLTAGE,
    AuxiliaryChannel,
    conversion_width,
    primary_mode,
)
from voltlab.acquisition.requests import RDE_ZERO_EXTERNAL_ACK
from voltlab.acquisition.sample_route import LocalBinding, LocalProfile
from voltlab.experiments import cv_reverse, sample_route
from voltlab.experiments.native_program import adc


class MissingRequest(ValueError):
    """A readable sample lacks the recorded command needed for continuation."""


def inspect(group, step, items, settings, state, summary):
    from voltlab.workflow import sample_bytes

    frozen = step["frozen"]
    row = {k: v for k, v in step["plan"].items() if k != "waitBefore"}
    plan, nominal, audit = sample_route.resolve(row)
    envelope = frozen["program"]["sampleEnvelope"]
    if nominal["method"] == "IMP" and "excitationBands" not in frozen["program"]:
        # Pre-calibrated-table VLTs are checked against their original schema.
        nominal.pop("excitationBands")
    if nominal["method"] == "IMP" and "longestIntegrationS" not in frozen["program"]:
        # Older records have no estimated single-window duration.
        nominal.pop("longestIntegrationS", None)
    if (
        nominal["method"] == "i-t"
        and nominal["points"] <= 256_000
        and "timedStorage" not in frozen["program"]
    ):
        # Older i-t plans already sent the requested count, but did not
        # display a comparison with the original host's rounded count.
        nominal.pop("timedStorage", None)
    if nominal.get("control") == "pulse-scan":
        # Older reviews only saved request/setup hashes and commanded times.
        for key in ("integrationUS", "clockHz", "halfPeriodS"):
            if key not in frozen["program"]:
                nominal.pop(key, None)
    program = dict(nominal, sampleEnvelope=envelope)
    raw = audit["operationalPlan"]["fields"]
    check = dict(row=row, scope="sample", raw=raw, coordinateAudit=audit, program=program)
    context = settings.get("capture", {})
    if (
        not items
        or (
            nominal.get("control") not in ("current", "impedance")
            and len(items) != nominal.get("channels", 1)
        )
        or settings.get("plannedDeviceCheck") != check
        or any(frozen.get(k) != v for k, v in check.items())
        or settings.get("conditionsFrom") != row
        or context.get("origin") != "sample-usb"
        or context.get("method") != step["type"]
        or group["port"] != envelope["devicePort"]
        or step["count"] != nominal["points"]
    ):
        raise ValueError("样品记录的接线、参数或方法与已核对方案不一致")
    sample_bytes.verify(items)
    if nominal.get("control") == "noise" and state in ("complete", "stopped"):
        from . import ecn_receipt

        return ecn_receipt.verify(plan, nominal, audit, items, envelope, summary, state)
    if nominal.get("control") == "stripping":
        if state in ("complete", "stopped"):
            from voltlab.workflow import psa_receipt

            return psa_receipt.verify(
                plan, nominal, audit, items, envelope, summary, stopped=state == "stopped"
            )
        return
    if nominal.get("control") == "electrolysis":
        from voltlab.workflow import be_receipt

        return be_receipt.verify(nominal, audit, items, envelope, summary, state)
    if nominal.get("control") == "open-circuit" and state in ("complete", "stopped"):
        from voltlab.workflow import ocp_sample

        return ocp_sample.verify(plan, nominal, audit, items, envelope, summary, state)
    if nominal.get("control") == "impedance" and state in ("complete", "stopped"):
        from voltlab.workflow import impedance_receipt

        return impedance_receipt.verify(plan, nominal, audit, items, envelope, summary, state)
    if nominal.get("control") == "current" and state in ("complete", "stopped"):
        from voltlab.workflow import current_receipt

        return current_receipt.verify(
            plan, nominal, audit, items, settings, envelope, summary, stopped=state == "stopped"
        )
    steps = nominal.get("control") == "potential-steps"
    mixed = nominal.get("control") == sample_route.sample_ssf.CONTROL
    pulse = nominal.get("control") in sample_route.sample_pulse.CONTROLS
    linear = nominal.get("control") == sample_route.sample_linear.CONTROL
    timed = nominal["method"] == "i-t"
    scan = nominal["method"] in ("CV", "LSV")
    stopped = (mixed or steps or pulse or linear or timed or scan) and state == "stopped"
    host_end = stopped or sample_route.host_end(nominal)
    if state != "complete" and not stopped:
        return
    name, (_, x, y, _) = items[0]
    size, meta = len(x), name.metadata
    trace = meta["样品采集核查"]
    series = trace["series"]
    binding = LocalBinding(LocalProfile(**trace["sample_profile"]))
    receipt = trailer.inspect_sample(trace)
    if nominal.get("openCircuitCenter"):
        native, raw = sample_route.lsv_center.compile_sweep(
            audit["operationalPlan"], nominal, trace, envelope
        )
        if (meta.get("实测开路电位 / V"), meta.get("居中起点 / V"), meta.get("居中终点 / V")) != (
            trace["lsv_center"]["potential_V"],
            raw["ei"],
            raw["ef"],
        ):
            raise ValueError("LSV 居中电位与原始方案或实测值不符")
    else:
        if "lsv_center" in trace:
            raise ValueError("非开路居中方案出现额外开路读数")
        native = adc(audit["operationalPlan"], ratio=trace["ratio"])
    unfinished, extra = (
        _adc_remainder(series, receipt, native, nominal["method"], size, stopped)
        if scan or timed or steps
        else (b"", 0)
    )
    extended = False
    if nominal["method"] == "FTACV" and receipt.excess and not stopped:
        from voltlab.acquisition.checks import ft_scan

        extended = (
            native.grid.segments == 1
            and ft_scan.extended_boundary(native, trace, receipt)
            and ft_scan.idle_confirmed(native, trace)
        )
        if not extended:
            raise ValueError("FTACV 余码或停止后独立回显不符")
    if (
        summary["points"] != size
        or not (1 if stopped and (scan or timed or steps) else 2) <= size <= step["count"]
        or summary["closed"] is not True
        or summary["exitSent"] is not True
        or summary["integrity"]["storage"] != "contiguous"
        or summary["integrity"]["metadata"] != "consistent"
        or meta.get("实验方案") != row
        or meta.get("计划点数") != step["count"]
        or trace.get("source") != "sample-usb"
        or trace.get("envelope") != envelope
        or sample_route.checked(binding, row, nominal) != envelope
        or trace.get("closed") is not True
        or trace.get("exit_sequence") != "sent"
        or trace["connection_check"].get("passed") is not True
        or series.get("external") is not True
        or series.get("state") != ("cancelled" if stopped else "complete")
        or series.get("received") != size
        or series.get("conversions")
        != (
            sample_route.sample_ssf.conversions(native, size)
            if mixed
            else size * nominal["conversions"] + extra
        )
        or not scan
        and series.get("window_prefix_hex")
        or "rejected" in series
        or "failure" in series
        or not extended
        and not (stopped and receipt.pause_verified)
        and receipt.marker != (len(trailer.MARKER) if host_end else 0)
        or (mixed or steps or pulse or linear or timed or scan)
        and trace["stop"]["sent"] != (1 if "paused_after" in trace["stop"] else 2 if host_end else 0)
        or receipt.missing
    ):
        raise ValueError("样品记录的点数、启动或退出证据不完整")
    coeff = [c for c in trace["calibration"]["rows"] if c["channel"] == 1 and c["span"] == 10.0]
    if len(coeff) != 1:
        raise ValueError("缺少本次量程的标定")
    auxiliary = sample_route.auxiliary_calibration(nominal, trace["calibration"]["rows"])
    spec = sample_route.channel(
        native, audit, coeff[0], arithmetic=series.get("arithmetic"), auxiliary=auxiliary
    )
    if auxiliary and (
        meta.get("辅助 ADC 零点 / V") != spec.aux_zero
        or meta.get("辅助 ADC 增益") != spec.aux_gain
        or (
            meta.get("各段采样模式") != [p.mode for p in native.parts]
            if mixed
            else meta.get("采样模式") != spec.wire_mode or meta.get("每点字节数") != spec.size
        )
    ):
        raise ValueError("同步辅助电压标定或采样模式与原码不一致")
    if (
        series.get("request_hex") != native.request.hex()
        or trace.get("applied_request_sha256") != sha256(native.request).hexdigest()
        or trace.get("applied_setup_sha256") != sha256(b"".join(p for p, _ in native.setup)).hexdigest()
        or series.get("spec") != json.loads(json.dumps(asdict(spec)))
    ):
        raise ValueError("样品原始请求与标定不符")
    if unfinished:
        from voltlab.acquisition.ocpt_run import validate_counts

        unit = sample_route.conversion_channel(spec)
        for j in range(extra):
            raw_word = unfinished[j * unit.size : (j + 1) * unit.size]
            validate_counts(raw_word, unit)
            point = unit.sample(raw_word, size * spec.reads + j, 0.0)
            if point.overflow or abs(point.value) >= envelope["maxCurrentA"]:
                raise ValueError("未完成采样窗中存在越限转换")
    fragment = receipt.interrupted
    if isinstance(spec, AuxiliaryChannel) and fragment:
        primary = sample_route.conversion_channel(spec).primary
        if len(fragment) >= primary.size:
            from voltlab.acquisition.ocpt_run import validate_counts

            current_word = fragment[: primary.size]
            validate_counts(current_word, primary)
            point = primary.sample(current_word, size * spec.reads + extra, 0.0)
            if point.overflow or abs(point.value) >= envelope["maxCurrentA"]:
                raise ValueError("未完成同步采样中存在越限电流")
    if (
        type(series.get("partial_bytes", 0)) is not int
        or series.get("partial_bytes", 0) != len(fragment)
        or series.get("partial_hex", "") != fragment.hex()
        or fragment
        and not _cancelled_prefix(trace["stop"], receipt, spec, size, stopped)
    ):
        raise ValueError("未交付的采样片段与停止时的分量或结束回执不一致")
    turn = series.get("tafel_turn")
    # A stop at the vertex has only the first receipt. linear_receipt
    # binds it to that leg's last full ADC word, not the planned endpoint.
    at_vertex = (
        linear
        and stopped
        and spec.method == "TAFEL"
        and turn is not None
        and size == spec.length // 2
        and len(turn["commands"]) < 3
        and trace["stop"] == turn["stop"]
    )
    if at_vertex and "post_stop_range" in series:
        raise ValueError("返程未启动，不能含有返程末档")
    if not at_vertex and (receipt.excess and not extended or "post_stop_range" in series):
        if isinstance(spec, AuxiliaryChannel):
            raise ValueError("双路采样收尾含未核实的余码")
        if spec.mode != 14 or spec.method not in ("CV", "LSV", "TAFEL"):
            raise ValueError("样品记录含未核实的停止余码")
        end = 3 * spec.reads
        word = name.source[f"原码字节 {end - 2}–{end} / LE"][-1]
        if not 0 <= word < 1 << 24 or int(word) != word:
            raise ValueError("末次自动量程原码无效")
        last = int(word).to_bytes(3, "little")
        if (
            type(series.get("post_stop_range")) is not int
            or series["post_stop_range"] != last[0]
            or name.source["量程码"][-1] != last[0]
            or not sample_route.scan_range_repeat(trace, native, last)
        ):
            raise ValueError("样品自动量程末档与停止回执不符")
    if nominal.get("quietSeconds"):
        ratio = trace["ratio"]
        hold = sample_route.quiet_setpoint(native, nominal["method"], ratio)
        if (
            trace.get("quiet_setpoint_V") != hold
            or not envelope["minPotentialV"] <= hold <= envelope["maxPotentialV"]
        ):
            raise ValueError("静置电位未通过记录回读核对")
    quiet.verify(trace.get("quiet"), nominal.get("quietSeconds", 0), spec, envelope["maxCurrentA"])
    if mixed:
        from voltlab.workflow import ssf_sample
        from voltlab.workflow.sine_receipt import verify_packets

        if (
            trace.get("digital_setpoint_V") != native.initial
            or series.get("arithmetic") != sample_route.ADC_ARITHMETIC
        ):
            raise ValueError("SSF 启动电位或原码换算版本异常")
        if fragment:
            frame = spec.at(size)[0]
            if (
                trace["stop"].get("ssf_frame_bytes") != frame.size
                or trace["stop"].get("ssf_inputs", 1) != 1 + frame.dual
                or trace["stop"].get("ssf_word_bytes") != frame.widths[0]
                or len(fragment) >= frame.size
            ):
                raise ValueError("SSF 半帧与停止段不符")
            sample_route.sample_ssf.check_frame(frame, fragment, 0, envelope["maxCurrentA"])
        verify_packets(trace, native, spec.method)
        return ssf_sample.verify(native, spec, items, audit, program, series, stopped)
    requests = trace.get("steps", ())
    # Calibration has its own responses. The six baseline switches and
    # method settings, in contrast, are logged as individual writes.
    if ((scan or timed) and not any("request_hex" in s for s in requests)) or (
        timed and any(not s.get("request_hex") for s in requests[4:])
    ):
        # Early files retained the slot IDs and ADC bytes, without the
        # command bodies. A reconstructed packet is not evidence of a write.
        raise MissingRequest(f"{spec.method} 记录缺少逐条请求报文。可重开查看数据，无法据此续跑序列")
    if timed or spec.method in ("CV", "LSV"):
        from voltlab.workflow.sine_receipt import verify_packets

        verify_packets(trace, native, spec.method)
    if spec.method in ("CV", "LSV"):
        levels = step_levels.sweep_levels(native, trace["ratio"], envelope)
        if (
            trace.get("scan_levels") != (levels or None)
            or meta.get("扫描数字设定（实际参比）") != (levels or None)
            or trace.get("digital_setpoint_V")
            != sample_route.setpoint(native, spec.method, trace["ratio"])
            or levels
            and series.get("arithmetic") != sample_route.SCAN_ARITHMETIC
        ):
            raise ValueError("扫描起点、量程或电位范围与设备标定不符")
    if timed:
        target = sample_route.setpoint(native, nominal["method"], trace["ratio"])
        expected = [native.request, *(pkt for pkt, _ in native.finish)]
        actual = trace["steps"][-len(expected) :]
        if (
            trace.get("digital_setpoint_V") != target
            or not envelope["minPotentialV"] <= target <= envelope["maxPotentialV"]
            or len(actual) != len(expected)
            or any(
                not entry.get("complete") or entry.get("request_hex") != pkt.hex()
                for entry, pkt in zip(actual, expected, strict=True)
            )
        ):
            raise ValueError("样品 i–t 实际电位、主请求或退出指令与方案不符")
    if steps or pulse:
        expected = [native.request, *(pkt for pkt, _ in native.finish)]
        target = sample_route.setpoint(native, nominal["method"], trace["ratio"])
        actual = trace["steps"][-len(expected) :]
        if (
            len(actual) != len(expected)
            or any(
                not entry.get("complete") or entry.get("request_hex") != pkt.hex()
                for entry, pkt in zip(actual, expected, strict=True)
            )
            or trace.get("digital_setpoint_V") != target
            or not envelope["minPotentialV"] <= target <= envelope["maxPotentialV"]
        ):
            raise ValueError("阶跃或脉冲请求及退出报文未逐条确认")
        if pulse:
            from voltlab.workflow import pulse_sample

            if spec.method.lower() in sample_route.sample_pulse.SINE:
                from voltlab.workflow import sine_receipt

                sine_receipt.verify(trace, native, envelope, size, stopped)
            elif spec.method == "FTACV":
                from voltlab.workflow.sine_receipt import verify

                verify(trace, native, envelope, size, stopped, fourier=True)
            elif spec.method in ("HMV", "IPAD"):
                if spec.method == "HMV":
                    lo, hi = native.bounds()
                    if (
                        not native.zero
                        or not binding.profile.rde_disconnected
                        or series.get("rde_disconnected") is not True
                        or trace.get("rotation")
                        != dict(
                            bytes=400,
                            reply=bytes([RDE_ZERO_EXTERNAL_ACK]).hex(),
                            sha256=sha256(native.wave.table).hexdigest(),
                        )
                        or series.get("startup_check") != trace["connection_check"]
                        or lo < envelope["minPotentialV"]
                        or hi > envelope["maxPotentialV"]
                    ):
                        raise ValueError("HMV 转速表、接线或电位范围与记录不符")
                from voltlab.workflow.sine_receipt import verify_packets

                verify_packets(trace, native, spec.method)

            return pulse_sample.verify(native, spec, items, audit, program, stopped)
        levels = sample_route.sample_steps.applied(
            native, audit["operationalPlan"], trace["ratio"], envelope
        )
        if trace.get("step_levels") != levels or (
            levels and meta.get("各段数字设定电位 / V") != levels["levelsV"]
        ):
            raise ValueError("阶跃电位记录与实际设备标定不符")
        _verify_steps(spec, items[0], audit, {**program, **(levels or {})}, stopped)
    else:
        if linear:
            from voltlab.workflow import linear_receipt

            linear_receipt.verify(trace, native, spec, name.source, envelope["maxCurrentA"], stopped)
        if linear or spec.method in ("CV", "LSV"):
            import numpy as np

            offset = audit["referenceOffsetV"]
            area = float(row["area"]) if str(row.get("area", "")).strip() else None
            if (
                offset is not None
                and not np.array_equal(name.source["方案折算电位 / V vs. RHE"], x + offset)
                or area
                and not np.array_equal(name.source["方案折算电流密度 / (mA/cm²)"], y * 1000 / area)
            ):
                raise ValueError("换算后的电位或电流密度与方案不符")
        area = float(row["area"]) if str(row.get("area", "")).strip() else None
        _verify_points(spec, raw, name.source, x, y, program, series, stopped=stopped, area=area)


def _adc_remainder(series, receipt, native, method, size, stopped):
    from voltlab.workflow.sample_bytes import decode_pending

    width = conversion_width(method, native.timing.mode)
    pair = primary_mode(method, native.timing.mode) != native.timing.mode
    full = decode_pending(series, receipt.interrupted, native.reads, width, paired=pair)
    if full or receipt.interrupted:
        if not stopped or size >= native.timing.count:
            raise ValueError("未完成采样窗与已保存点数不符")
        if (pair or series.get("arithmetic") == sample_route.SCAN_ARITHMETIC) and not series.get(
            "unfinished_sha256"
        ):
            raise ValueError("未完成采样窗的原码摘要缺失")
    return full, len(full) // width


def _cancelled_prefix(stop, receipt, spec, count, stopped):
    # The driver may stop between two reads of the same frame. A prefix
    # must have been read *before* ESC. Drain bytes cannot complete it.
    return (
        stopped
        and count < spec.length
        and 0 < len(receipt.interrupted) < spec.size
        and stop.get("format") == 1
        and stop.get("sent") == (1 if "paused_after" in stop else 2)
        and receipt.tail == trailer.MARKER
        and not receipt.excess
        and type(stop.get("quiet_ms")) in (int, float)
        and 400 <= stop["quiet_ms"] <= 3500
        and stop.get("replies") in (["55", "aa"], ["e0e0e0e0e055", "aa"])
    )


def _adc_words(spec, source, count):
    pair = isinstance(spec, AuxiliaryChannel)
    nwords = spec.reads * (2 if pair else 1)
    width = spec.size // nwords
    words = [source[f"原码字节 {i * width + 1}–{(i + 1) * width} / LE"] for i in range(nwords)]
    if pair != (VOLTAGE in source) or pair and len(source[VOLTAGE]) != count:
        raise ValueError("同步辅助电压记录与采样计划不符")
    return pair, words, width


def _verify_points(spec, raw, source, x, y, program, series, *, stopped=False, area=None):
    unit = sample_route.conversion_channel(spec)
    pair, words, width = _adc_words(spec, source, len(x))
    timed = spec.method == "i-t"
    linear = program.get("control") == sample_route.sample_linear.CONTROL
    turns = {}
    manual = False
    if not timed:
        axis, first, span = sample_route.sample_linear.coordinates(
            spec, raw, sample_route.scan_bounds(raw)
        )
        if "manual_reverse" in series:
            if not cv_reverse.available(spec, raw):
                raise ValueError("此扫描不支持手动反扫")
            turns = cv_reverse.verify_events(series["manual_reverse"], len(y))
    threshold, q = program["chargeLimitC"], 0.0
    if timed:
        dt_us = round(float(raw["dt"]) * 1_000_000)
        native_time = 0.0
        density = source.get("方案折算电流密度 / (mA/cm²)")
        if (area is None) != (density is None):
            raise ValueError("样品 i–t 电流密度列与电极面积不匹配")
    for i, value in enumerate(y):
        parts = []
        for col in words:
            word = col[i]
            if not 0 <= word < 1 << (width * 8) or int(word) != word:
                raise ValueError("样品 ADC 原码无效")
            part = int(word).to_bytes(width, "little")
            parts.append(part)
            if spec.reads > 1 and (not pair or len(parts) % 2 == 0):
                data = b"".join(parts[-2:]) if pair else part
                conversion = unit.sample(data, i * spec.reads + len(parts) // (2 if pair else 1) - 1, 0.0)
                if (
                    conversion.overflow
                    or abs(conversion.value) >= program["sampleEnvelope"]["maxCurrentA"]
                ):
                    raise ValueError("样品原码含超过保护限值的转换")
        if spec.mode == 14 and parts[-2 if pair else -1][0] != source["量程码"][i]:
            raise ValueError("样品原码与自动量程码不符")
        frame = b"".join(parts)
        if pair:
            from voltlab.acquisition.ocpt_run import validate_counts

            validate_counts(frame, spec)
            if spec.voltage(frame) != source[VOLTAGE][i]:
                raise ValueError("同步辅助电压与独立标定原码不符")
        point = spec.sample(frame, i, q)
        q = point.charge
        if timed:
            expected = (i + 1) * dt_us / 1_000_000
            native_time = single(native_time + spec.interval)
            if (
                source["接收序号"][i] != i + 1
                or source["原厂累加时间 / s"][i] != native_time
                or source["ADC 校正电压 / V"][i] != point.volts
                or density is not None
                and density[i] != point.value * 1000 / area
            ):
                raise ValueError("样品 i–t 的序号、原厂时间、电压或电流密度与原码不符")
        else:
            segment = axis.segment if manual else 1 if i < first else 2 + (i - first) // span
            expected = next(axis)
            if i + 1 in turns:
                if axis.segment != turns[i + 1]:
                    raise ValueError("CV 反扫段号不符")
                axis.reverse()
                manual = True
        if (
            x[i] != expected
            or point.overflow
            or point.value != value
            or abs(value) >= program["sampleEnvelope"]["maxCurrentA"]
            or not linear
            and source["接收累积电量 / C"][i] != q
            or not timed
            and (
                linear
                and "接收累积电量 / C" in source
                or source["扫描段号"][i] != segment
                or source["实际灵敏度 / (A/V)"][i] != point.sensitivity
                or source["ADC 校正电压 / V"][i] != point.volts
                or source["接收序号"][i] != i + 1
            )
            or threshold is not None
            and abs(q) >= threshold
            and i + 1 < len(y)
        ):
            raise ValueError("样品原码复算与坐标、电流或截止点不符")
    full = len(y) == spec.length
    if timed:
        reasons = (["charge"] if threshold is not None and abs(q) >= threshold else []) + (
            ["time"] if full else []
        )
        if stopped:
            if reasons or "endpoint" in series:
                raise ValueError("样品 i–t 的人工中止记录与自动截止证据冲突")
            return
        if not reasons or series.get("endpoint") != dict(
            index=len(y), charge_C=q, reasons=reasons, limit_C=threshold
        ):
            raise ValueError("样品 i–t 未达到核对的电量或时长截止")
    elif not full and not stopped:
        raise ValueError("样品扫描未收齐")


def _verify_steps(spec, item, audit, program, stopped):
    from voltlab.acquisition.ocpt_run import validate_counts
    from voltlab.experiments.sample_steps import positions

    name, (kind, x, y, _) = item
    charge = 0.0
    source = name.source
    pair, words, width = _adc_words(spec, source, len(x))
    shift = audit["referenceOffsetV"]
    area = float(audit["inputPlan"].get("area") or 0)
    cc = spec.method == "CC"
    if kind != ("C" if cc else "t") or not stopped and len(y) != spec.length:
        raise ValueError("阶跃曲线量纲或点数与方案不符")
    schedule = positions(program)
    for i, value in enumerate(y):
        cycle, step, target = next(schedule)
        if any(not 0 <= data[i] < 1 << (8 * width) or data[i] != int(data[i]) for data in words):
            raise ValueError("阶跃原码不是有效整数")
        raw = b"".join(int(data[i]).to_bytes(width, "little") for data in words)
        if pair and spec.voltage(raw) != source[VOLTAGE][i]:
            raise ValueError("阶跃辅助电压与原码不符")
        validate_counts(raw, spec)
        point = spec.sample(raw, i, charge)
        charge = point.charge
        if (
            x[i] != single((i + 1) * spec.interval)
            or value != (charge if cc else point.value)
            or cc
            and source["电流 / A"][i] != point.value
            or area
            and source["方案折算电流密度 / (mA/cm²)"][i] != point.value * 1000 / area
            or source["接收累积电量 / C"][i] != charge
            or source["循环序号"][i] != cycle
            or source["阶跃序号"][i] != step
            or source["设定电位 / V"][i] != target
            or shift is not None
            and source["方案折算电位 / V vs. RHE"][i] != target + shift
            or point.overflow
            or abs(point.value) >= program["sampleEnvelope"]["maxCurrentA"]
        ):
            raise ValueError("阶跃原码复算与时序、电流、电量或电位不符")
