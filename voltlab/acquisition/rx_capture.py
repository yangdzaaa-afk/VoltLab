"""Bounded receive-only file transport for testing the numerical acquisition path.

VLRX/1 is an independent offline interchange file, NOT a device protocol.
The first frame is a UTF-8 descriptor. Each following frame carries contiguous
measurement bytes from one channel. Frames are length and CRC32 prefixed.
"""

import hashlib
import io
import json
import struct
import zlib
from dataclasses import asdict

import numpy as np

from voltlab.acquisition.decoders.adc import Channel, Receiver, single, sweep, timed
from voltlab.acquisition.decoders.charge_adc import Charge, SweepStep
from voltlab.acquisition.decoders.fft_adc import EIS_METHODS, SPECTRAL_FIELDS, Window
from voltlab.acquisition.decoders.potential_adc import MODES as POTENTIAL_METHODS
from voltlab.acquisition.decoders.potential_adc import Potential
from voltlab.acquisition.decoders.pulse_adc import WIDTH as PULSE_METHODS
from voltlab.acquisition.decoders.pulse_adc import Pulse

MAGIC = b"VLRX/1\n"
HEADER = struct.Struct("<II")
CAP = 2 * 1024 * 1024
MAX_BLOCKS = 300000
MAX_FILE = 160 * 1024 * 1024


def pack(data):
    data = bytes(data)
    if not 1 <= len(data) <= CAP:
        raise ValueError("接收测试块的长度无效")
    return HEADER.pack(len(data), zlib.crc32(data)) + data


def header(spec, axis, origin):
    context = {"channel": asdict(spec), "axis": axis, "origin": origin}
    return MAGIC + pack(
        json.dumps(context, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    )


def _frame(stream, max_size):
    head = stream.read(HEADER.size)
    if not head:
        return None
    if len(head) != HEADER.size:
        raise EOFError("记录块的头部不完整")
    size, checksum = HEADER.unpack(head)
    if not 0 < size <= max_size:
        raise ValueError("接收测试块的长度异常")
    block = stream.read(size)
    if len(block) != size:
        raise EOFError("记录块中途截断")
    if zlib.crc32(block) != checksum:
        raise ValueError("记录块校验失败")
    return block


def coordinates(spec, axis):
    if type(axis) is not dict:
        raise ValueError("接收记录缺少坐标描述")
    if isinstance(spec, Window):
        if spec.method == "IMP":
            if axis:
                raise ValueError("IMP 从每一对采样窗读取设定频率")
            return (spec.settings[j if len(spec.settings) > 1 else 0][0] for j in range(spec.length))
        column = "time" if spec.method == "IMPT" else "potential"
        values = axis.get(column)
        if set(axis) != {column} or type(values) is not list or len(values) != spec.length:
            raise ValueError("请逐窗指定时间或电位")
        lo, hi = (0.0, 1.0e10) if column == "time" else (-100.0, 100.0)
        if any(type(v) not in (int, float) or not lo <= v <= hi for v in values):
            raise ValueError("阻抗坐标列有异常数值")
        if column == "time" and any(v < u for u, v in zip(values, values[1:])):
            raise ValueError("阻抗时间坐标不能倒退")
        return iter(values)
    if spec.method in ("CV", "LSV"):
        if set(axis) != {"start", "low", "high", "up"}:
            raise ValueError("请指定扫描起点、上下限和方向")
        return sweep(spec, **axis)
    if spec.method in ("SCV", "TAFEL") or (isinstance(spec, (Pulse, SweepStep)) and spec.kind == "E"):
        # Start each recorded linear run from its own resolved initial value.
        rows = axis.get("segments")
        if set(axis) != {"segments"} or type(rows) is not list or not 0 < len(rows) <= 10000:
            raise ValueError("需要已核实的扫描段列表")
        total = 0
        for r in rows:
            if (
                type(r) is not list
                or len(r) != 3
                or type(r[2]) is not int
                or r[2] < 1
                or any(type(v) not in (int, float) or not -100.0 <= v <= 100.0 for v in r[:2])
                or not r[1]
                or abs(r[0] + r[1] * (r[2] - 1)) > 100
            ):
                raise ValueError("扫描段需给出起点、有符号步长和点数")
            total += r[2]
        if total != spec.length:
            raise ValueError("扫描段点数之和与预期不符")

        def steps():
            for first, step, length in rows:
                val = single(first)
                inc = single(step)
                for j in range(length):
                    yield val
                    val = single(val + inc)

        return steps()
    if axis:
        raise ValueError("计时记录使用采样间隔")
    if isinstance(spec, (Charge, SweepStep)):
        return (single(j * single(spec.interval)) for j in range(1, spec.length + 1))
    if isinstance(spec, (Pulse, Potential)):
        return (j * spec.interval for j in range(1, spec.length + 1))
    return timed(spec)


def _descriptor(stream):
    if stream.read(len(MAGIC)) != MAGIC:
        raise ValueError("未识别的离线接收记录，需 VLRX/1")
    try:
        header_ = _frame(stream, 65536)
        d = json.loads(header_.decode("utf-8")) if header_ else {}
        if type(d) is not dict or set(d) != {"axis", "channel", "origin"}:
            raise ValueError("离线接收记录的描述不完整")
        if d["origin"] not in ("synthetic", "external"):
            raise ValueError("需标明是合成数据还是外部字节")
        channel = d["channel"]
        key = channel.get("method")
        cls = Pulse if key in PULSE_METHODS else Potential if key in POTENTIAL_METHODS else Channel
        if key in ("CC", "SSF"):
            cls = Charge if key == "CC" else SweepStep
        if key in EIS_METHODS:
            cls = Window
        spec = cls(**channel)
        return spec, d["axis"], d["origin"]
    except (
        AttributeError,
        TypeError,
        EOFError,
        OverflowError,
        RecursionError,
        UnicodeError,
        json.JSONDecodeError,
    ):
        raise ValueError("无法读取离线接收记录的描述") from None


def fft_traces(a, spec, info, source, title, name_type):
    info.update(
        {
            "每点读取次数": spec.n * 2,
            "每路窗长": spec.n,
            "坐标来源": "随窗给定",
            "第二通道满标度 / V": spec.second_scale,
            "第二通道零点 / V": spec.second_zero,
            "第二通道增益": spec.second_gain,
            "接收范围": "已接受的三字节双路 FFT 窗，不含重测和量程判定",
        }
    )
    values = []

    def push(label, data):
        name = name_type(title + (" · " + label if label else ""))
        name.technique = spec.method
        name.scan = None
        name.source = source
        name.metadata = dict(info)
        if label:
            name.metadata["通道"] = label
        values.append((name, data))

    x, re, im = a[:3]
    if spec.method == "IMP":
        source.pop("频率 / Hz", None)
        push("", ("Z", re, -im, x))
    else:
        kind = "ZE" if spec.method == "IMPE" else "ZT"
        for label, y in (("|Z|", source["幅值 / Ω"]), ("Re", re), ("Im", im)):
            push(label, (kind, x, y, None))
    return values


def read(stream, title, name_type):
    spec, axis, origin = _descriptor(stream)
    xs = coordinates(spec, axis)
    rec = Receiver(spec)
    h = hashlib.sha256()
    fft = isinstance(spec, Window)
    if fft:
        cols = list(SPECTRAL_FIELDS)
        nbase = 3
        multi = True
        has_current = has_overflow = has_code = with_q = False
    else:
        potential = isinstance(spec, Potential)
        multi = potential or isinstance(spec, (Pulse, Charge, SweepStep))
        with_q = spec.charge if multi else spec.method in ("CV", "LSV", "CA", "i-t")
        labels = spec.labels if multi else ("",)
        has_code = spec.mode == 14 or spec.method == "BE" or (potential and bool(spec.codes))
        has_overflow = spec.overflow_at is not None and spec.method not in ("OCPT", "ACV", "SHACV", "BE")
        has_current = spec.current if potential else spec.method != "OCPT"
        cols = ["ADC 计数", "校准后 / V"]
        if potential:
            cols = [f"ADC 计数 {j + 1}" for j in range(len(spec.channel))]
            cols += [f"换算电压 {j + 1} / V" for j in range(len(spec.channel))]
            cols += spec.extras
        elif isinstance(spec, (Charge, SweepStep)):
            n = 2 if isinstance(spec, SweepStep) and spec.dual else 1
            cols = [f"ADC 计数 {j + 1}" for j in range(n)]
            cols += [f"换算电压 {j + 1} / V" for j in range(n)]
            cols += spec.extras
        elif multi:
            probe = spec.sample(bytes(spec.size), 1, 0.0)
            cols = [f"ADC 计数 {j + 1}" for j in range(len(probe.counts))]
            cols += [f"换算电压 {j + 1} / V" for j in range(len(probe.volts))]
            cols += [
                "状态字节" if spec.method == "HMV" else f"辅助电压 {j + 1} / V"
                for j in range(len(probe.auxiliary))
            ]
        if has_current:
            cols.append("灵敏度 / (A V⁻¹)")
        if has_overflow:
            cols.append("溢出标志")
        if has_code:
            cols.append("量程码")
        if with_q:
            cols.append("接收累积电量 / C")
        nbase = len(labels) + 1
    # Split the exact original bytes into integers of <= 5 bytes. Each
    # has an exact roundtrip through numeric tables and VLT floating columns.
    groups = [(j, min(j + 5, spec.size)) for j in range(0, spec.size, 5)] if spec.size <= 80 else []
    cols.extend(f"原码字节 {i + 1}–{j} / LE" for i, j in groups)
    if spec.length * (len(cols) + nbase) > 24_000_000:
        raise ValueError("接收记录超过当前一次导入的容量")
    blocks = 0
    issue = ""
    pieces = []
    while True:
        try:
            block = _frame(stream, CAP)
        except (EOFError, ValueError) as exc:
            issue = str(exc)
            break
        if block is None:
            break
        blocks += 1
        if blocks > MAX_BLOCKS:
            raise ValueError("接收测试块过多")
        if rec.state == "payload":
            issue = "预期点数之后还有记录块"
            break
        h.update(block)
        data = memoryview(bytes(rec.pending) + block)
        for start in range(0, len(block), 65536):
            # Limit temporary Point objects even in a large transfer.
            if start and rec.state == "payload":
                issue = "预期点数之后还有字节"
                break
            before = rec.count
            ps = rec.feed(block[start : start + 65536])
            if ps:
                rows = np.empty((len(ps), nbase + len(cols)), dtype=float)
                for j, p in enumerate(ps):
                    row = (
                        [next(xs), *p.values, *p.counts, *p.volts, *p.auxiliary]
                        if multi
                        else [next(xs), p.value, p.adc, p.volts]
                    )
                    if has_current:
                        row.append(p.sensitivity)
                    if has_overflow:
                        row.append(p.overflow)
                    if has_code:
                        row.append(p.code)
                    if with_q:
                        row.append(p.charge)
                    offset = j * spec.size
                    row.extend(int.from_bytes(data[offset + a : offset + b], "little") for a, b in groups)
                    rows[j] = row
                pieces.append(rows)
                data = data[(rec.count - before) * spec.size :]
            if rec.state in ("invalid", "excess"):
                issue = rec.detail
                break
        if issue:
            break
    status = rec.close()
    if rec.count < 2:
        raise ValueError("没有足够的完整可信点。" + (issue or rec.detail))
    a = np.vstack(pieces).T
    state = "异常截断" if issue or status != "payload" else "收齐预期字节"
    origin_text = "合成自检" if origin == "synthetic" else "外部字节 · 未验证"
    title = f"{title} · {origin_text}" + (" · 片段" if state == "异常截断" else "")
    source = dict(zip(cols, a[nbase:], strict=True))
    info = {
        "格式": "VoltLab 接收记录 VLRX/1",
        "来源": origin_text,
        "方法": spec.method,
        "接收状态": state,
        "设备结束": "没有设备确认",
        "采样模式": spec.mode,
        "有效点数": rec.count,
        "计划点数": spec.length,
        "输入块数": blocks,
        "换算字节数": rec.offset,
        "每点字节数": spec.size,
        "ADC 满标度 / V": spec.full_scale,
        "ADC 零点 / V": spec.adc_zero,
        "ADC 增益": spec.adc_gain,
        "坐标来源": "按给定实验参数推算",
        "完整输入块 SHA-256": h.hexdigest(),
    }
    if not groups:
        info["原始字节"] = "每点超过 80 字节，原始内容请保留 VLRX 文件"
    if issue or status != "payload":
        info["恢复提示"] = issue or rec.detail
    if fft:
        return fft_traces(a, spec, info, source, title, name_type)
    scan = spec.rate * 1000 if not multi and spec.rate else None
    info.update(
        {
            "每点读取次数": len(spec.widths) if multi else spec.reads,
            "累积除数": spec.divider,
            "采样间隔 / s": spec.interval,
        }
    )
    if spec.positive:
        info["电流方向"] = "氧化为正" if spec.positive == "anodic" else "还原为正"
    if has_overflow:
        info["溢出点数"] = rec.overflows
        info["溢出阈值 / V"] = spec.overflow_at
    if scan:
        info["扫速 / mV s⁻¹"] = scan
        info["电位间隔 / V"] = spec.step
        info["起始电位 / V"] = axis["start"]
        info["上限电位 / V"] = axis["high"]
        info["下限电位 / V"] = axis["low"]
    if has_code:
        info["特殊量程分支"] = int(spec.special_range)
    if potential:
        if spec.method == "ECN":
            info["显示平均点数"] = 1
            if with_q:
                info["电量方向"] = "按方向切换前的电流累积，与显示的正负号可能不同"
            if spec.channel == "IU":
                info["第二通道满标度 / V"] = spec.second_scale
                info["第二通道零点 / V"] = spec.second_zero
                info["第二通道增益"] = spec.second_gain
        if spec.channel != "I":
            info["电压放大倍数"] = spec.amplification
        if spec.codes:
            info["状态 2 和 3 的量程码"] = list(spec.codes)
    elif isinstance(spec, Charge):
        info["电量来源"] = "专用标定" if spec.initial else "电流逐点累积"
        info["电量方向"] = "接收累积电量在显示符号切换之前保存"
        if spec.initial:
            info["初始读数"] = list(spec.initial)
            info["电量标定除数"] = spec.calibration
            info["奇偶标志修正"] = int(spec.tagged)
        k = spec.kind
    elif isinstance(spec, SweepStep):
        info["当前分段"] = "扫描" if spec.phase == "sweep" else "阶跃"
        info["每通道每点读取次数"] = spec.reads
        if spec.dual:
            info["第二通道满标度 / V"] = spec.second_scale
            info["第二通道零点 / V"] = spec.second_zero
            info["第二通道增益"] = spec.second_gain
        k = spec.kind
    elif multi:
        if spec.pulse is not None:
            info["脉冲幅度 / V"] = spec.pulse
        if spec.divisors:
            info["各分量除数"] = list(spec.divisors)
        if spec.cycles:
            info["相位分组前计数"] = spec.cycles
        if spec.method in ("ACV", "SHACV", "BE"):
            info["溢出说明"] = "此分支未判定溢出"
        k = spec.kind
    else:
        k = "V" if spec.method == "OCPT" else "t" if spec.method in ("CA", "i-t") else "E"
    out = []

    def emit(label, kind, y):
        name = name_type(title + (" · " + label if label else ""))
        name.technique = spec.method
        name.scan = scan
        name.source = source
        name.metadata = dict(info)
        if label:
            name.metadata["通道"] = label
        out.append((name, (kind, a[0], y, None)))

    for j, label in enumerate(labels, 1):
        emit(label, spec.kinds[j - 1] if potential else k, a[j])
    if spec.method == "BE":
        emit("电量", "C", source["接收累积电量 / C"])
    return out


def bundle(path, name_type):
    if path.stat().st_size > MAX_FILE:
        raise ValueError("接收记录文件过大")
    with path.open("rb") as fp:
        return read(fp, path.name, name_type)


def demo(interrupt=False):
    """Deterministic transfer exercising response splitting and an overflow."""
    spec = Channel(
        method="i-t",
        mode=2,
        length=1000,
        full_scale=10.0,
        adc_zero=0.001,
        adc_gain=1.002,
        overflow_at=9.8,
        interval=0.01,
        positive="cathodic",
        sensitivity=1.0e-6,
    )
    t = (np.arange(spec.length) + 1) * spec.interval
    signal = (
        1.35
        + 4.2 * np.exp(-0.5 * ((t - 2.65) / 0.24) ** 2)
        + 3.3 * np.exp(-0.5 * ((t - 6.65) / 0.47) ** 2)
    )
    values = np.rint(((-signal * spec.adc_gain + spec.adc_zero) / spec.full_scale + 1) * 32768).astype(
        "<u2"
    )
    values[350] = 65535
    data = values.tobytes()
    if interrupt:
        data = data[:1501]
    out = io.BytesIO()
    out.write(header(spec, {}, "synthetic"))
    for i in range(0, len(data), 57):
        out.write(pack(data[i : i + 57]))
    return out.getvalue()


def pulse_demo():
    """Square-wave two-channel signal split at different byte offsets."""
    spec = Pulse("SWV", 1, 240, 2.5, 0.0, 1.0, 2.4, 0.04, "anodic", 1e-5)
    e = -0.38 + np.arange(spec.length) * 0.004
    peak = np.exp(-0.5 * ((e - 0.014) / 0.042) ** 2) + 0.53 * np.exp(-0.5 * ((e - 0.277) / 0.035) ** 2)
    drift = e * 0.11 + 0.33
    values = np.rint(
        (1 + np.column_stack((drift + peak, -0.02 + drift - 0.44 * peak)) / spec.full_scale) * 32768
    ).astype("<u2")
    data = values.tobytes()
    return header(spec, {"segments": [[-0.38, 0.004, spec.length]]}, "synthetic") + b"".join(
        pack(data[i : i + 13]) for i in range(0, len(data), 13)
    )


def impedance_demo():
    """A known synthetic series R and parallel RC, using full 2048-point windows."""
    n = 2048
    freq = np.geomspace(50000.0, 0.5, 51)
    center = 119
    div = 180
    sens = 1.0e-4
    amp = 50
    settings = [(float(f), center / (n * float(f)), div, sens, amp) for f in freq]
    spec = Window("IMP", "fft24", len(freq), n, 2.5, 0.0, 1.0, 2.5, 0.0, 1.0, settings)
    cycle = np.exp(1j * 2 * np.pi * center * np.arange(n) / n)

    def raw(v):
        adc = np.rint((1 + v / 2.5) * 32768 * div).astype("<u4")
        return adc.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()

    payload = bytearray()
    for f in freq:
        z = 12.0 + 180.0 / (1 + 2j * np.pi * f * 180.0 * 0.00008)
        u = 0.002 * cycle
        payload.extend(raw(-(u / z).real / sens))
        payload.extend(raw(u.real * amp))
    return header(spec, {}, "synthetic") + b"".join(
        pack(payload[k : k + 5017]) for k in range(0, len(payload), 5017)
    )
