"""Import a verified dummy-cell diagnostic into the normal VLT analysis workflow."""

import hashlib
import json
from pathlib import Path

import numpy as np

from voltlab.acquisition.current_stream import Drive, drive_axis
from voltlab.acquisition.we1_record import verify
from voltlab.data import TraceName
from voltlab.workflow.sessions import Recorder, describe_items, load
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


def convert(source, destination):
    """Publish only after numerical verification, durable writing and exact reopen."""
    source = Path(source)
    if source.stat().st_size > 2 * 1024 * 1024:
        raise ValueError("固定 WE1 诊断记录超过读取上限")
    return convert_bytes(source.read_bytes(), destination, label=source.name)


def convert_bytes(raw, destination, *, label):
    """A suite line is an immutable record too. Its bytes are hashed separately."""
    destination = Path(destination)
    if destination.suffix.lower() != ".vlt":
        raise ValueError("请选择 VLT 输出文件")
    if type(raw) is not bytes or len(raw) > 2 * 1024 * 1024:
        raise ValueError("固定 WE1 诊断记录超过读取上限")
    record = verify(json.loads(raw.decode("utf-8-sig")))
    result = items(record, digest=hashlib.sha256(raw).hexdigest(), label=label)
    settings = dict(
        mode="raw",
        basis="original",
        shift="",
        recipe=[],
        capture=dict(method=record.plan.method, origin="we1", channel=0),
    )
    meta = describe_items(result)
    counts = [m[3] for m in meta]
    with staging(destination) as temp:
        rec = Recorder(temp, meta, encode(settings), "instrument")
        try:
            rec.write(iter_blocks(result, [0] * len(result), counts), state="complete")
        finally:
            rec.close()
        restored, actual, state = load(temp)
        if state != "complete" or actual != settings or len(restored) != len(result):
            raise ValueError("WE1 VLT 回读失败")
        for (a, (ak, ax, ay, _)), (b, (bk, bx, by, _)) in zip(result, restored):
            if (
                str(a) != str(b)
                or ak != bk
                or a.metadata != b.metadata
                or not np.array_equal(ax, bx)
                or not np.array_equal(ay, by)
                or list(a.source) != list(b.source)
                or any(not np.array_equal(a.source[k], b.source[k]) for k in a.source)
            ):
                raise ValueError("WE1 VLT 回读数值或原码不符")
        publish(temp, destination)
    return record.summary()
