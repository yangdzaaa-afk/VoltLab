"""Verify current programs against the saved approval and actual ordered ADC words."""

import json
from dataclasses import asdict
from hashlib import sha256
from types import SimpleNamespace

from voltlab.acquisition import sample_current as driver
from voltlab.acquisition import trailer
from voltlab.acquisition.sample_route import LocalBinding, LocalProfile
from voltlab.experiments import sample_route
from voltlab.workflow.current_sample import columns, monitor_column, raw_fields, values, width
from voltlab.workflow.incoming import measurement


def _spec(spec):
    return json.loads(json.dumps(asdict(spec))) if spec else None


def verify(plan, program, audit, items, settings, envelope, summary, *, stopped):
    row = audit["inputPlan"]
    trace = items[0][0].metadata["样品采集核查"]
    series = trace["series"]
    binding = LocalBinding(LocalProfile(**trace["sample_profile"]))
    if (
        trace.get("source") != "sample-usb"
        or trace.get("envelope") != envelope
        or trace.get("opened") is not True
        or trace.get("closed") is not True
        or trace.get("exit_sequence") != "sent"
        or trace["firmware"]["version"] != "22.02"
        or trace["firmware"]["revision"] != "2022-10-11"
        or sample_route.checked(binding, row, program) != envelope
        or series.get("external") is not True
        or series.get("state") != ("cancelled" if stopped else "complete")
        or any(k in series for k in ("rejected", "failure"))
        or not driver.checked_stop(trace["stop"], plan.method, not stopped)
        or series.get("terminal_hex") != ("63" if plan.method == "CP" and not stopped else None)
        or bool(settings["capture"].get("phased")) != bool(program["holdPoints"])
        or len(items) != 1 + int(bool(program["holdPoints"]))
        or summary["closed"] is not True
        or summary["exitSent"] is not True
        or summary["integrity"]["storage"] != "contiguous"
        or summary["integrity"]["metadata"] != "consistent"
    ):
        raise ValueError("恒流记录的端口、停止或终止证据不完整")
    voltage, hold, factory, packet = driver.parameters(
        plan, trace["calibration"]["rows"], trace["ratio"], envelope
    )
    slots = [
        112,
        112,
        112,
        63,
        1,
        93,
        94,
        95,
        92,
        91,
        *(p[0] for p, _ in plan.setup),
        packet[0],
        *(p[0] for p, _ in plan.finish),
    ]
    if (
        series.get("request_hex") != packet.hex()
        or series.get("factory_request_hex") != factory.hex()
        or series.get("spec") != _spec(voltage)
        or series.get("hold_spec") != _spec(hold)
        or trace.get("applied_request_sha256") != sha256(packet).hexdigest()
        or trace.get("applied_setup_sha256") != program["setupSha256"]
        or series.get("range_settle_ms", 0) < 200
        or [s.get("slot") for s in trace["steps"]] != slots
        or any(s.get("complete") is not True for s in trace["steps"])
    ):
        raise ValueError("恒流请求、量程或标定与已核对方案不符")
    size = sum(len(d[1]) for _, d in items)
    if (
        size != summary["points"]
        or size != series.get("received")
        or not (1 if stopped else 2) <= size <= program["points"]
    ):
        raise ValueError("恒流原码与文件点数不符")
    expected = measurement(SimpleNamespace(design=row))
    for j, (name, (kind, x, _, _)) in enumerate(items):
        meta = name.metadata
        if (
            name.technique != plan.method
            or kind != ("t" if j else "V")
            or meta.get("原码来源") != "sample-usb"
            or meta.get("有效点数") != len(x)
            or not stopped
            and len(x) < (1 if j else 2)
            or meta.get("总保护点数") != program["points"]
            or (
                "intervalFactor" in program
                and (
                    meta.get("输入间隔 / s") != program["requestedInterval"]
                    or meta.get("间隔倍数") != program["intervalFactor"]
                    or meta.get("采样间隔 / s")
                    != program["requestedInterval"] * program["intervalFactor"]
                )
            )
            or meta.get("通道") != ("保持电流" if j else "恒流电位")
            or meta.get("实验方案") != row
            or meta.get("测量条件") != expected
            or meta.get("输入方案标度审核") != audit
            or meta.get("样品采集核查") != trace
        ):
            raise ValueError("恒流通道、参比或输入条件不符")
    state = driver.CurrentState(plan, voltage, hold, envelope)
    _verify_words(items, program, audit, size, state)
    lost = driver.interrupted_word(trailer.inspect(trace["stop"]), state, series, stopped=stopped)
    if lost != series.get("undelivered_hex"):
        raise ValueError("恒流中止片段与未交付原码不符")
    if (None if stopped else state.finish()) != series.get("endpoint"):
        raise ValueError("恒流换向、保持或分段点数与记录不符")


def _verify_words(items, program, audit, size, state):
    row = audit["inputPlan"]
    interval = float(audit["operationalPlan"]["fields"]["dt"]) * program.get("intervalFactor", 1)
    offset = audit["referenceOffsetV"]
    area = float(row["area"]) if str(row.get("area", "")).strip() else None
    labels = [columns(program, j, offset, area) for j in range(len(items))]
    parts = raw_fields(program)
    from voltlab.acquisition.decoders.paired_adc import VOLTAGE
    from voltlab.acquisition.decoders.potential_adc import CONTROL_CURRENT

    signal = monitor_column(program)
    for name, (_, x, _, _) in items:
        found = {VOLTAGE, CONTROL_CURRENT}.intersection(name.source)
        if found != ({signal} if signal else set()):
            raise ValueError("CP 辅助信号与计划不符")
        if signal and (
            len(name.source[signal]) != len(x)
            or name.metadata.get("采样模式") != state.voltage.wire_mode
            or name.metadata.get("辅助 ADC 零点 / V") != state.voltage.aux_zero
            or name.metadata.get("辅助 ADC 增益") != state.voltage.aux_gain
            or name.metadata.get("每点字节数") != width(program)
        ):
            raise ValueError("CP 辅助原码或独立标定不符")
    last = 0
    for order in range(1, size + 1):
        for j, (name, (_, x, y, _)) in enumerate(items):
            i = state.counts[j]
            if i < len(x) and name.source["接收序号"][i] == order:
                break
        else:
            raise ValueError("恒流接收次序不连续")
        raw = bytearray()
        for field, n in parts:
            word = name.source[field][i]
            if not 0 <= word < 1 << (8 * n) or int(word) != word:
                raise ValueError("恒流原码字无效")
            raw.extend(int(word).to_bytes(n, "little"))
        pt = state.accept(bytes(raw))
        elapsed = name.source["主机收到时间 / s"][i]
        result = values(program, pt, elapsed, interval, offset, area)
        if (
            elapsed < last
            or j != pt.channel
            or i + 1 != pt.index
            or x[i] != result[0]
            or y[i] != result[1]
            or any(name.source[k][i] != result[idx] for k, idx in labels[j].items())
        ):
            raise ValueError("恒流原码复算与时间、电位、保持电流或控制设定不符")
        last = elapsed
