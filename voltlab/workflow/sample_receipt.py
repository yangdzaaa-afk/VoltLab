"""Validate a saved sample against its own approved step before another output."""

from dataclasses import asdict
from hashlib import sha256

from voltlab.acquisition import trailer
from voltlab.acquisition.checks import quiet
from voltlab.acquisition.decoders.adc import sweep
from voltlab.acquisition.sample_route import LocalBinding, LocalProfile
from voltlab.experiments import sample_route
from voltlab.experiments.native_program import adc


def inspect(group, step, items, settings, state, summary):
    from voltlab.workflow import sample_bytes

    frozen = step["frozen"]
    row = {k: v for k, v in step["plan"].items() if k != "waitBefore"}
    plan, nominal, audit = sample_route.resolve(row)
    envelope = frozen["program"]["sampleEnvelope"]
    program = dict(nominal, sampleEnvelope=envelope)
    raw = audit["operationalPlan"]["fields"]
    check = dict(row=row, scope="sample", raw=raw, coordinateAudit=audit, program=program)
    context = settings.get("capture", {})
    if (
        not items
        or (nominal.get("control") not in ("current", "impedance") and len(items) != 1)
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
    if state != "complete":
        return
    name, (_, x, y, _) = items[0]
    size, meta = len(x), name.metadata
    trace = meta["样品采集核查"]
    series = trace["series"]
    binding = LocalBinding(LocalProfile(**trace["sample_profile"]))
    receipt = trailer.inspect(trace["stop"])
    if (
        summary["points"] != size
        or not 2 <= size <= step["count"]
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
        or series.get("state") != "complete"
        or series.get("received") != size
        or series.get("conversions") != size * nominal["conversions"]
        or series.get("partial_hex")
        or series.get("window_prefix_hex")
        or "rejected" in series
        or receipt.interrupted
        or receipt.marker != len(trailer.MARKER)
        or receipt.missing
    ):
        raise ValueError("样品记录的点数、启动或退出证据不完整")
    native = adc(audit["operationalPlan"], ratio=trace["ratio"])
    coeff = [c for c in trace["calibration"]["rows"] if c["channel"] == 1 and c["span"] == 10.0]
    if len(coeff) != 1:
        raise ValueError("缺少本次量程的标定")
    spec = sample_route.channel(native, audit, coeff[0], arithmetic=series.get("arithmetic"))
    if (
        series.get("request_hex") != native.request.hex()
        or trace.get("applied_request_sha256") != sha256(native.request).hexdigest()
        or trace.get("applied_setup_sha256") != sha256(b"".join(p for p, _ in native.setup)).hexdigest()
        or series.get("spec") != asdict(spec)
    ):
        raise ValueError("样品原始请求与标定不符")
    if receipt.excess or "post_stop_range" in series:
        if spec.mode != 14 or spec.method not in ("CV", "LSV"):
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
        hold = (
            quiet.hold_voltage(native, ratio)
            if nominal["method"] == "i-t"
            else sample_route.setpoint(native, nominal["method"], ratio)
        )
        if (
            trace.get("quiet_setpoint_V") != hold
            or not envelope["minPotentialV"] <= hold <= envelope["maxPotentialV"]
        ):
            raise ValueError("静置电位未通过记录回读核对")
    quiet.verify(trace.get("quiet"), nominal.get("quietSeconds", 0), spec, envelope["maxCurrentA"])
    _verify_points(spec, raw, name.source, x, y, program, series)


def _verify_points(spec, raw, source, x, y, program, series):
    unit = sample_route.conversion_channel(spec)
    width = spec.size // spec.reads
    words = [source[f"原码字节 {i * width + 1}–{(i + 1) * width} / LE"] for i in range(spec.reads)]
    timed = spec.method == "i-t"
    axis = None if timed else sweep(spec, *sample_route.scan_bounds(raw))
    threshold, q = program["chargeLimitC"], 0.0
    for i, value in enumerate(y):
        parts = []
        for col in words:
            word = col[i]
            if not 0 <= word < 1 << (width * 8) or int(word) != word:
                raise ValueError("样品 ADC 原码无效")
            part = int(word).to_bytes(width, "little")
            if spec.reads > 1:
                conversion = unit.sample(part, i * spec.reads + len(parts), 0.0)
                if (
                    conversion.overflow
                    or abs(conversion.value) >= program["sampleEnvelope"]["maxCurrentA"]
                ):
                    raise ValueError("样品原码含超过保护限值的转换")
            parts.append(part)
        if spec.mode == 14 and parts[-1][0] != source["量程码"][i]:
            raise ValueError("样品原码与自动量程码不符")
        point = spec.sample(b"".join(parts), i, q)
        q = point.charge
        expected = (i + 1) * round(float(raw["dt"]) * 1000) / 1000 if timed else next(axis)
        if (
            x[i] != expected
            or point.overflow
            or point.value != value
            or abs(value) >= program["sampleEnvelope"]["maxCurrentA"]
            or source["接收累积电量 / C"][i] != q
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
        if not reasons or series.get("endpoint") != dict(
            index=len(y), charge_C=q, reasons=reasons, limit_C=threshold
        ):
            raise ValueError("样品 i–t 未达到核对的电量或时长截止")
    elif not full:
        raise ValueError("样品扫描未收齐")
