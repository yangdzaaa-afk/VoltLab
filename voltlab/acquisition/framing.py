"""Bounded receive-only file transport for testing the numerical acquisition path.

VLRX/1 is an independent offline interchange file, NOT a device protocol.
The first frame is a UTF-8 descriptor. Each following frame carries contiguous
measurement bytes from one channel. Frames are length and CRC32 prefixed.
"""

import json
import struct
import zlib
from dataclasses import asdict

from voltlab.acquisition.decoders.adc import Channel, single, sweep, timed
from voltlab.acquisition.decoders.charge_adc import Charge, SweepStep
from voltlab.acquisition.decoders.fft_adc import EIS_METHODS, Window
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

    def encode():
        return json.dumps(context, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()

    payload = encode()
    if isinstance(spec, Window) and len(payload) > 65536:
        # Preserve full precision when long swept grids repeat fixed conditions.
        columns = [col[0] if len(set(col)) == 1 else col for col in zip(*spec.settings, strict=True)]
        context["channel"]["settings"] = {"columns": columns}
        payload = encode()
    if len(payload) > 65536:
        raise ValueError("接收记录描述过长，请减少逐窗条件或点数")
    return MAGIC + pack(payload)


def frame(stream, max_size):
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
        if spec.method == "IMPT" and set(axis) == {"time_step"}:
            dt = axis["time_step"]
            if type(dt) not in (int, float) or not 0 < dt <= 1e10 / spec.length:
                raise ValueError("请核对阻抗试读时间间隔")
            return (i * dt for i in range(1, spec.length + 1))
        if spec.method == "IMPE" and set(axis) == {"bias"}:
            from voltlab.data.impedance_program import biases

            row = axis["bias"]
            if type(row) is not list or len(row) != 3:
                raise ValueError("请核对偏置扫描的起点、终点与步长")
            x = biases(*row)
            if len(x) != spec.length:
                raise ValueError("偏置扫描步数和阻抗窗数不一致")
            return iter(x)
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
    if spec.method in ("FTACV", "HMV") and set(axis) != {"segments"}:
        from .modulated_stream import coordinates as modulated_coordinates

        return modulated_coordinates(spec, axis)
    if spec.method in ("DPA", "DDPA", "TPA") and axis:
        from .decoders.pulse_clock import coordinates as pulse_coordinates

        return pulse_coordinates(spec, axis)
    if "increment" in axis and (spec.method == "SCV" or isinstance(spec, Pulse)):
        from .decoders.scan_axis import staircase

        return staircase(spec, axis)
    if spec.method in ("CV", "LSV"):
        if set(axis) == {"start", "low", "high", "up", "grid"} and axis["grid"] == "ideal":
            from .decoders.scan_axis import continuous

            return continuous(spec, axis["start"], axis["low"], axis["high"], axis["up"])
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
    if spec.method == "OCPT" and axis == {"grid": "ideal"}:
        # New trials share the indexed live axis. Preserve the cumulative
        # single-precision clock for existing VLRX files with an empty axis.
        return (j * spec.interval for j in range(1, spec.length + 1))
    if axis and spec.method in ("CPCR", "ISTEP"):
        from .current_stream import Drive

        Drive.from_axis(spec, axis)
    elif axis:
        raise ValueError("计时记录使用采样间隔")
    if spec.method == "ECN":
        return timed(spec)
    if isinstance(spec, (Charge, SweepStep)) or spec.method in ("IPAD", "STEP"):
        return (single(j * single(spec.interval)) for j in range(1, spec.length + 1))
    if isinstance(spec, (Pulse, Potential)):
        return (j * spec.interval for j in range(1, spec.length + 1))
    return timed(spec)


def descriptor(stream):
    if stream.read(len(MAGIC)) != MAGIC:
        raise ValueError("未识别的离线接收记录，需 VLRX/1")
    try:
        header_ = frame(stream, 65536)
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
            settings = channel.get("settings")
            if type(settings) is dict:
                n = channel.get("length")
                columns = settings.get("columns")
                if (
                    type(n) is not int
                    or not 1 <= n <= 10000
                    or set(settings) != {"columns"}
                    or type(columns) is not list
                    or len(columns) != 5
                    or any(
                        type(c) not in (int, float) and (type(c) is not list or len(c) != n)
                        for c in columns
                    )
                ):
                    raise ValueError("逐窗条件的列数或长度不正确")
                channel["settings"] = tuple(
                    zip(*(c if type(c) is list else [c] * n for c in columns), strict=True)
                )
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
