"""Import a verified dummy-cell diagnostic into the normal VLT analysis workflow."""

import hashlib
import json
import sqlite3
from pathlib import Path

import numpy as np

from voltlab.acquisition.current_stream import Drive, drive_axis
from voltlab.acquisition.we1_record import verify
from voltlab.data import TraceName
from voltlab.workflow.sessions import Recorder, describe, describe_items, load
from voltlab.workflow.storage.channels import encode, iter_blocks
from voltlab.workflow.storage.publish import publish, staging


def items(record, *, digest, label):
    """Native voltage and current only. A passive dummy has no RHE reference."""
    spec = record.spec
    trace = record.trace
    info = {
        "格式": "VoltLab USB",
        "来源": "CHI660E · 外接 WE1 模拟电解池",
        "方法": record.plan.method,
        "内置电阻": False,
        "外接模拟电解池": "100 Ω 串联 (1 kΩ ∥ 100 µF)，CE–RE 另有 1 kΩ",
        "网络名义值": trace["series"]["load"],
        "电位说明": "外接无源模拟电解池的 RE–WE1 电位，不应用 RHE 换算。元件名义值不代表精度标定。",
        "采样间隔 / s": spec.interval,
        "接收状态": "已完成",
        "有效点数": len(record.samples),
        "计划点数": len(record.samples),
        "结束方式": "包边界终止标记" if record.plan.method == "PSA" else "固定程序点数",
        "固件": trace["firmware"]["version"],
        "退出序列": "已发送",
        "端口关闭": True,
        "原始 JSON SHA-256": digest,
        "输入文件": label,
        "WE1 原始记录": trace,
        "记录版本": trace.get("schema", "未标版本的诊断记录"),
        "每点字节数": spec.size,
        "ADC 电压列版本": 1,
        "ADC 满标度 / V": spec.full_scale,
        "ADC 零点 / V": spec.adc_zero,
        "ADC 增益": spec.adc_gain,
        "累积除数": spec.divider,
        "坐标来源": "原厂float32电位扫轴，主机收到时间另列。"
        if record.plan.method == "HMV"
        else "采样序号乘仪器间隔，按原厂 float32 保存。主机收到时间另列。",
    }
    if trace.get("started_at"):
        info["开始时间"] = trace["started_at"]
    name = TraceName(f"{record.plan.method} · WE1" + (" · 反向" if trace["reverse"] else ""))
    name.technique = record.plan.method
    name.metadata = info
    p = record.samples
    name.source = {
        "接收序号": np.array([s.index for s in p], dtype=float),
        "仪器采样时间 / s": np.array([s.index * spec.interval for s in p]),
        "主机收到时间 / s": np.array([s.arrival for s in p]),
        "溢出标志": np.zeros(len(p)),
    }
    if record.plan.method == "HMV":
        packets = [spec.sample(s.raw, s.index, 0.0) for s in p]
        for j in (0, 1):
            name.source[f"调制分量 {j + 1} / A"] = np.array([s.volts[j] * s.sensitivity for s in packets])
            a = 5 * j
            name.source[f"原码字节 {a + 1}–{a + 5} / LE"] = np.array(
                [int.from_bytes(s.raw[a : a + 5], "little") for s in p], dtype=float
            )
            name.source[f"调制分量 {j + 1} ADC / V"] = np.array([s.volts[j] for s in packets])
        info["电流说明"] = "两路调制电流的有符号半差，不是直流电流或转速反馈。"
    else:
        name.source[f"原码字节 1–{spec.size} / LE"] = np.array(
            [int.from_bytes(s.raw, "little") for s in p], dtype=float
        )
        name.source["ADC 校正电压 / V"] = np.array([s.voltage for s in p])
    if p and p[0].tag is not None:
        name.source["状态字节"] = np.array([s.tag for s in p], dtype=float)
    if record.plan.method == "CP":
        name.source["恒流段号"] = np.arange(len(p)) // 25 + 1
        name.source["设定电流 / mA"] = np.array([-0.01 if s.tag == 0 else 0.01 for s in p])
    elif record.plan.method in ("CPCR", "ISTEP"):
        drive = Drive.from_axis(spec, drive_axis(record.plan))
        name.source.update(drive.columns(len(p)))
        info["电位下限 / V vs. Ref."] = drive.low
        info["电位上限 / V vs. Ref."] = drive.high
        info["电流列说明"] = "按固定程序计算的设定值，氧化为正，未独立测量输出电流。"
        if record.plan.method == "CPCR":
            if record.trace.get("driver_revision", 1) == 1:
                name.source["设定电流 / mA"] *= -1
            info["斜坡起点 / mA"] = 0
            info["原厂电流方向映射"] = "CPCR 驱动字段转换为氧化正约定，与 ISTEP 保持一致。"
    k = "t" if record.plan.method in ("i-t", "BE") else "E" if record.plan.method == "HMV" else "V"
    result = [
        (
            name,
            (
                k,
                np.array(
                    [
                        record.plan.native.coordinate(s.index) if record.plan.method == "HMV" else s.time
                        for s in p
                    ]
                ),
                np.array([s.value for s in p]),
                None,
            ),
        )
    ]
    if record.monitor:
        monitor = TraceName("PSA · WE1 · 沉积监测")
        monitor.technique = "PSA"
        monitor.metadata = dict(
            info,
            通道="沉积监测电流",
            有效点数=len(record.monitor),
            计划点数=len(record.monitor),
            坐标来源="实际沉积监测时刻，不与溶出段共用采样时钟。",
        )
        monitor.source = {
            "原码字节 1–4 / LE": np.array(
                [int.from_bytes(s.raw, "little") for s in record.monitor], dtype=float
            ),
            "原厂监测电量 / C": np.array([s.native_charge for s in record.monitor]),
        }
        result.append(
            (
                monitor,
                (
                    "t",
                    np.array([s.time for s in record.monitor]),
                    np.array([s.value for s in record.monitor]),
                    None,
                ),
            )
        )
    return result


MAX_BYTES = 2 * 1024 * 1024
LINES = (".jsonl", ".ndjson")


def _read(source):
    with source.open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("WE1 输入超过读取上限 2 MiB")
    return data


def inputs(paths):
    """Use the same byte boundaries and labels in the desktop and CSV audit."""
    for source in paths:
        try:
            data = _read(source)
        except (OSError, ValueError) as exc:
            yield source.name, b"", str(exc)
            continue
        if source.suffix.lower() in LINES:
            lines = data.splitlines()
            if not lines:
                yield source.name, b"", "整组日志为空"
            elif len(lines) > 4096:
                yield source.name, b"", "整组日志超过 4096 行，请分批导入"
            else:
                for index, line in enumerate(lines, 1):
                    yield source.stem + f"-{index:02}.json", line, ""
        else:
            yield source.name, data, ""


def _unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("JSON 中存在重复字段，无法确定原始值")
    return data


def audit(raw, row):
    if type(raw) is not bytes or len(raw) > MAX_BYTES:
        raise ValueError("固定 WE1 诊断记录超过读取上限")
    row["sha256"] = hashlib.sha256(raw).hexdigest()
    try:
        trace = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("无法解析 WE1 JSON，请检查编码和记录完整性") from exc
    if isinstance(trace, dict) and trace.get("error"):
        row["device_error"] = str(trace["error"])
    record = verify(trace)
    row.update(
        revision=record.trace.get("driver_revision"),
        segments=record.plan.segments if record.plan.method == "CP" else None,
        **record.summary(),
    )
    return record


def convert(source, destination):
    """Publish only after numerical verification, durable writing and exact reopen."""
    source = Path(source)
    return convert_bytes(_read(source), destination, label=source.name)


def convert_bytes(raw, destination, *, label):
    """A suite line is an immutable record too. Its bytes are hashed separately."""
    destination = Path(destination)
    if destination.suffix.lower() != ".vlt":
        raise ValueError("请选择 VLT 输出文件")
    row = {}
    record = audit(raw, row)
    _write(record, row["sha256"], label, destination)
    return record.summary()


def _settings(record):
    return dict(
        mode="raw",
        basis="original",
        shift="",
        recipe=[],
        capture=dict(method=record.plan.method, origin="we1", channel=0),
    )


def _check(path, record, digest, label=None):
    restored, actual, state = load(path)
    summary = describe(path)
    if (
        state != "complete"
        or summary["source"] != "instrument"
        or summary["changes"]
        or encode(actual) != encode(_settings(record))
    ):
        raise ValueError("WE1 VLT 回读失败")
    if label is None:
        # A renamed input must not rewrite the first import's provenance.
        label = restored[0][0].metadata["输入文件"]
        if not isinstance(label, str) or not label:
            raise ValueError("原输入文件名缺失")
    expected = items(record, digest=digest, label=label)
    if encode(describe_items(expected)) != encode(describe_items(restored)):
        raise ValueError("WE1 VLT 回读通道或元数据不符")
    for (a, (_, ax, ay, _)), (b, (_, bx, by, _)) in zip(expected, restored, strict=True):
        if (
            not np.array_equal(ax, bx)
            or not np.array_equal(ay, by)
            or any(not np.array_equal(a.source[k], b.source[k]) for k in a.source)
        ):
            raise ValueError("WE1 VLT 回读数值或原码不符")
    return summary


def _write(record, digest, label, destination):
    result = items(record, digest=digest, label=label)
    meta = describe_items(result)
    counts = [m[3] for m in meta]
    with staging(destination) as temp:
        rec = Recorder(temp, meta, encode(_settings(record)), "instrument")
        try:
            rec.write(iter_blocks(result, [0] * len(result), counts), state="complete")
        finally:
            rec.close()
        summary = _check(temp, record, digest, label)
        publish(temp, destination)
    return dict(summary, file=destination.name)


def import_history(paths, folder):
    """Commit each verified entry independently. Leave questionable originals in place."""
    report = []
    for path in map(Path, paths):
        for number, (label, raw, issue) in enumerate(inputs([path]), 1):
            row = dict(file=path.name, status="review")
            if not issue and path.suffix.lower() in LINES:
                row["line"] = number
            report.append(row)
            try:
                if issue:
                    raise ValueError(issue)
                record = audit(raw, row)
                digest = row["sha256"]
                destination = folder / f"WE1-{record.plan.method}-{digest}.vlt"
                folder.mkdir(parents=True, exist_ok=True)
                try:
                    summary = _write(record, digest, label, destination)
                except FileExistsError:
                    if destination.is_symlink() or not destination.is_file():
                        raise ValueError("已有目标不是常规文件")
                    summary = _check(destination, record, digest)
                    status = "existing"
                else:
                    status = "imported"
                row.update(status=status, record=summary)
            except (
                OSError,
                ValueError,
                sqlite3.Error,
                TypeError,
                KeyError,
                IndexError,
                OverflowError,
                RecursionError,
                AttributeError,
            ) as exc:
                row.update(reason=str(exc) or type(exc).__name__)
    return report
