"""Desktop file dialogs and progress for isolated multi-file conversion."""

import math
from dataclasses import asdict
from hashlib import sha256

from voltlab.acquisition import trailer
from voltlab.acquisition.checks import quiet, step_levels
from voltlab.desktop import dialogs
from voltlab.experiments import sample_route
from voltlab.formats import vendor_direct, vendor_imp_template, vendor_usb
from voltlab.formats.text_export import Options
from voltlab.formats.vendor_cv import checked
from voltlab.formats.vendor_cv_template import MAX_TEMPLATE, encode, fingerprint, selected_native
from voltlab.workflow import sample_bytes, sample_receipt
from voltlab.workflow.conversion import Batch
from voltlab.workflow.sine_receipt import verify_packets
from voltlab.workflow.storage.publish import publish, staging


def select(api, _command, _payload):
    if api._conversion and api._conversion.active:
        raise ValueError("请先完成当前批次")
    files = dialogs.open_files(("CHI (*.bin)",), multiple=True)
    if not files:
        return None
    api._conversion = Batch(files)
    return [s.path.name for s in api._conversion.sources]


def convert(api, command, payload):
    batch = api._conversion
    if batch is None:
        raise ValueError("请先选择 BIN 文件")
    if command == "convertPreview":
        return batch.preview(payload["index"], Options(**payload["options"]))
    if command == "convertBegin":
        options = Options(**payload)
        parent = dialogs.folder()
        return batch.begin(parent, options) if parent else None
    if command == "convertStep":
        return batch.step()
    try:
        return batch.finish()
    finally:
        api._conversion = None


def _usb_original(item):
    """Check the selected record itself, including re-opened VLTs and projects."""
    name, (kind, x, y, extra) = item
    meta, method = name.metadata, name.technique
    trace = meta["样品采集核查"]
    series = trace["series"]
    stopped = meta["接收状态"] == "stopped"
    if (
        meta["原码来源"] != "sample-usb"
        or meta["来源"] != "样品 USB"
        or trace["source"] != "sample-usb"
        or trace["closed"] is not True
        or trace["exit_sequence"] != "sent"
        or trace["connection_check"]["passed"] is not True
        or meta["端口关闭"] is not True
        or meta["采集退出"] != "sent"
        or meta["接收状态"] not in ("complete", "stopped")
        or series["state"] != ("cancelled" if stopped else "complete")
        or series["external"] is not True
        or meta.get("数据范围") == "导出片段"
        or any(k in meta for k in ("恢复提示", "通道", "内置电阻"))
        or not meta.get(sample_bytes.FIELD)
        or any(k in series for k in ("failure", "rejected"))
    ):
        raise ValueError("需要已完成或已停止且确认退出的 VoltLab 样品 USB 原始记录")
    row = meta["实验方案"]
    _, program, audit = sample_route.resolve(row)
    fields = audit["operationalPlan"]["fields"]
    if program["method"] != method:
        raise ValueError("记录方法与方案不一致")
    automatic = program["automatic"]
    envelope = trace["envelope"]
    if program.get("openCircuitCenter"):
        native, fields = sample_route.lsv_center.compile_sweep(
            audit["operationalPlan"], program, trace, envelope
        )
        if (meta["实测开路电位 / V"], meta["居中起点 / V"], meta["居中终点 / V"]) != (
            trace["lsv_center"]["potential_V"],
            fields["ei"],
            fields["ef"],
        ):
            raise ValueError("开路居中后电位不一致")
    else:
        if "lsv_center" in trace:
            raise ValueError("记录含方案之外的开路读数")
        native = sample_route.adc(audit["operationalPlan"], ratio=trace["ratio"])
    timed = method == "i-t"
    interval = float(fields["dt"]) if timed else float(fields["si"]) / float(fields["v"])
    if (
        meta["输入方案标度审核"] != audit
        or kind != ("t" if timed else "E")
        or extra is not None
        or not 1 <= len(x) <= program["points"]
        or meta["计划点数"] != program["points"]
        or any(n != len(x) for n in (len(y), meta["有效点数"], series["received"]))
        or meta["采样间隔 / s"] != interval
        or meta["名义设定电位 / V"] != float(audit["operationalPlan"]["fields"]["ei"])
        or not timed
        and meta["自动量程"] != automatic
        or ("量程码" in name.source) != automatic
        or meta.get("灵敏度 / (A/V)") != (None if automatic else float(fields["sens"]))
        or meta.get("静置时间 / s", 0) != float(fields["qt"])
        or not timed
        and (meta["扫描步长 / mV"] != float(fields["si"]) or meta["扫速 / (mV/s)"] != float(fields["v"]))
        or timed
        and not math.isclose(program["points"] * interval, float(fields["duration"]), rel_tol=1e-12)
    ):
        raise ValueError("CHI 双列需要可核对的设置、时间和实收点数")
    stop = trailer.inspect(trace["stop"])
    if stop.missing or stop.marker != len(trailer.MARKER) or trace["stop"]["sent"] != 2:
        raise ValueError("USB 记录结束标记不完整")
    sample_bytes.verify([item])
    _, extra_words = sample_receipt._adc_remainder(series, stop, native, method, len(x), stopped)
    if stop.excess or "post_stop_range" in series:
        if not automatic or program.get("auxiliaryVoltage"):
            raise ValueError("USB 记录存在未核实的停止余码")
        end = 3 * native.reads
        last = int(name.source[f"原码字节 {end - 2}–{end} / LE"][-1]).to_bytes(3, "little")
        if series.get("post_stop_range") != last[0] or not sample_route.scan_range_repeat(
            trace, native, last
        ):
            raise ValueError("自动量程收尾档位与记录不符")
    verify_packets(trace, native, method)
    if not timed:
        levels = step_levels.sweep_levels(native, trace["ratio"], envelope) or None
        if trace.get("scan_levels") != levels or meta.get("扫描数字设定（实际参比）") != levels:
            raise ValueError("扫描数字设定与实际请求不一致")
    rows = [c for c in trace["calibration"]["rows"] if c["channel"] == 1 and c["span"] == 10]
    if len(rows) != 1:
        raise ValueError("未能核对本次量程的唯一标定记录")
    coeff = rows[0]
    auxiliary = sample_route.auxiliary_calibration(program, trace["calibration"]["rows"])
    spec = sample_route.channel(
        native, audit, coeff, arithmetic=series.get("arithmetic"), auxiliary=auxiliary
    )
    if auxiliary and (
        meta["辅助 ADC 零点 / V"] != spec.aux_zero or meta["辅助 ADC 增益"] != spec.aux_gain
    ):
        raise ValueError("辅助输入的标定与记录不符")
    if (
        series.get("partial_bytes", 0) != len(stop.interrupted)
        or series.get("partial_hex", "") != stop.interrupted.hex()
        or stop.interrupted
        and not sample_receipt._cancelled_prefix(trace["stop"], stop, spec, len(x), stopped)
    ):
        raise ValueError("未完成采样片段与停止记录不符")
    if (
        series["spec"] != asdict(spec)
        or trace["applied_request_sha256"] != sha256(native.request).hexdigest()
        or trace["applied_setup_sha256"] != sha256(b"".join(p for p, _ in native.setup)).hexdigest()
        or series["request_hex"] != native.request.hex()
        or trace["digital_setpoint_V"] != sample_route.setpoint(native, method, trace["ratio"])
        or series["conversions"] != len(x) * native.reads + extra_words
        or meta["ADC 零点 / V"] != spec.adc_zero
        or meta["ADC 增益"] != spec.adc_gain
        or meta["ADC 满标度 / V"] != spec.full_scale
        or meta["累积除数"] != spec.divider
        or meta["采样模式"] != getattr(spec, "wire_mode", spec.mode)
        or meta["电流方向"] != "氧化为正"
    ):
        raise ValueError("USB 请求、标定或采样设置不一致")
    quiet.verify(trace.get("quiet"), float(fields["qt"]), spec, envelope["maxCurrentA"])
    area = float(row["area"]) if str(row.get("area", "")).strip() else None
    sample_receipt._verify_points(
        spec,
        fields,
        name.source,
        x,
        y,
        dict(program, sampleEnvelope=envelope),
        series,
        stopped=stopped,
        area=area,
    )
    return vendor_usb.original(
        method,
        fields,
        x,
        y,
        program=program,
        stopped=stopped,
        manual=bool(series.get("manual_reverse")),
        operator="operator_stop" in trace,
        charge_end="charge" in series.get("endpoint", {}).get("reasons", ()),
    )


def export_chi(api, command, payload):
    """Use exactly one selected raw trace, never a provisional/live or plotted view."""
    if api._capture.pending:
        raise ValueError("请先结束采集并选中原始记录，再进行 CHI TXT 交换")
    ids = (payload or {}).get("ids")
    if (
        type(ids) is not list
        or len(ids) != 1
        or type(ids[0]) is not int
        or not 0 <= ids[0] < len(api._items)
    ):
        raise ValueError("请只选中一条原始 CV、LSV、i–t 或 IMP")
    item = api._items[ids[0]]
    method = getattr(item[0], "technique", None)
    info = getattr(item[0], "metadata", None) or {}
    usb = info.get("格式") == "VoltLab 样品 USB" and method in vendor_direct.FIELDS
    try:
        original = _usb_original(item) if usb else vendor_direct.checked_original(item)
    except (KeyError, TypeError, IndexError, AttributeError, ArithmeticError) as exc:
        raise ValueError("缺少可核对的采集设置或原码，请使用完整原始记录") from exc
    if original is not None:
        source = original
        warning = source.warning
    elif method == "IMP":
        source = vendor_imp_template.checked(item)
        warning = source.warning + " 仅已核对 60 点 Imp FT 布局，须提供同一原厂配套模板。"
    elif method in ("LSV", "i-t"):
        raise ValueError(
            "请重新导入完整的原厂固定量程单通道 BIN 或 TXT。缺少原始来源、扫描条件或含额外处理的记录不能直接交换，可用原始数据表导出 CSV。"
        )
    else:
        source = checked(item)
        if not selected_native(item[0]):
            raise ValueError("所选 CV 未记录已知 CHI 原厂来源，不能从模板复制实验来源与型号")
        warning = (
            source.warning + " 需要已存在且同一实验时间、扫描条件及逐点电位完全匹配的原厂 CV TXT 模板。"
        )
    token = fingerprint(item, source)
    if command == "chiExportPreview":
        return dict(
            name=str(item[0]),
            points=len(source.x),
            method=method,
            token=token,
            direct=original is not None,
            usb=usb,
            warningEn=original.warning_en if usb else "",
            conditions=original.header.split("\r\n\r\n")[1] if original else "",
            warning=warning + " 本接口只写 TXT，不直接写 BIN。",
        )
    if payload.get("token") != token:
        raise ValueError("数据选择或原始记录已变化，请重新确认")
    if usb:
        path = dialogs.select_destination(f"VoltLab-USB-{method}.txt")
        if path is None:
            return "已取消"
        with staging(path) as temp:
            with temp.open("xb") as stream:
                vendor_usb.write(original, stream)
            publish(temp, path)
        return "已保存到 " + str(path)
    if original is not None:
        return dialogs.save_as(f"VoltLab-CHI-{method}.txt", vendor_direct.encode(original))
    template = dialogs.open_file(f"CHI {method} 原厂 TXT 模板 (*.txt)")
    if template is None:
        return None
    if template.suffix.lower() != ".txt":
        raise ValueError("请选择原厂 TXT 模板")
    with template.open("rb") as stream:
        raw = stream.read(MAX_TEMPLATE + 1)
    writer = vendor_imp_template.encode if method == "IMP" else encode
    data, _ = writer(item, raw, template.name)
    return dialogs.save_as(f"VoltLab-CHI-{method}.txt", data)


COMMANDS = {
    "chiExportPreview": export_chi,
    "chiExport": export_chi,
    "convertPick": select,
    "convertPreview": convert,
    "convertBegin": convert,
    "convertStep": convert,
    "convertFinish": convert,
}
