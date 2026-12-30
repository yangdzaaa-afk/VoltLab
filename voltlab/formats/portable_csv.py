"""A self-describing, single-curve raw CSV, with no inferred analysis parameters.

The table has its normal SI-valued columns first, followed by one reserved
metadata column. Its first data row contains a compact JSON descriptor; all
subsequent rows leave that column empty. It is not a VLT acquisition archive.
"""

import csv
import hashlib
import io
import json
import math
import re

import numpy as np

from voltlab.data import TraceName
from voltlab.data.tables import RAW, columns, literal

MARKER = "VoltLab raw CSV/1 metadata"
PREFIX = "VoltLab raw CSV/"
MAX_DESCRIPTOR = 32_767  # Excel cell limit (bytes, intentionally conservative)
MAX_HEADER = 128 * 1024
MAX_EXTRA = 128

# Retain only portable scalar provenance. In particular, a resistor/WE1 check
# must not become an ordinary sample merely through CSV round-tripping. Device
# capture receipts, raw frame arrays and full experiment state belong in VLT.
CONTEXT = (
    "通道",
    "来源",
    "原始来源 SHA-256",
    "设备结束",
    "实验时间",
    "开始时间",
    "采样间隔 / s",
    "坐标来源",
    "内置电阻",
    "外接模拟电解池",
    "未记录参比",
    "电位说明",
    "接收状态",
    "恢复提示",
    "溢出点数",
)


def fail():
    return ValueError("VoltLab 原始 CSV 的格式或条件不完整，请核对文件")


def scalar(value):
    return (
        value is None
        or type(value) in (str, bool, int)
        or (type(value) is float and math.isfinite(value))
    )


def optional_number(value, *, positive=False):
    if value is None or value == "":
        return True
    if type(value) not in (str, float, int):
        return False
    try:
        number = float(value)
    except (ValueError, OverflowError):
        return False
    return math.isfinite(number) and (not positive or number > 0)


def measurement(value):
    """Validate representation, not whether conditions suffice to convert RHE.

    A partial reference or an unknown reference label is still useful recorded
    information. Do not invent missing values or reinterpret explicit raw data.
    """
    if not isinstance(value, dict) or set(value) - {"area", "basis", "ref"}:
        raise fail()
    if not optional_number(value.get("area"), positive=True):
        raise fail()
    if value.get("basis") not in (None, "", "original", "raw", "rhe"):
        raise fail()
    ref = value.get("ref")
    if ref is not None:
        if not isinstance(ref, dict) or set(ref) - {"kind", "temp", "ph", "offset"}:
            raise fail()
        if ref.get("kind") is not None and type(ref["kind"]) is not str:
            raise fail()
        if not all(optional_number(ref.get(key)) for key in ("temp", "ph", "offset")):
            raise fail()
    return value


def descriptor(value):
    required = {"kind", "curve", "technique", "scan", "points", "scope", "extra", "context"}
    if not isinstance(value, dict) or set(value) - {"conditions"} != required:
        raise fail()
    kind, labels = value["kind"], value["extra"]
    if (
        type(kind) is not str
        or kind not in RAW
        or type(value["curve"]) is not str
        or (value["technique"] is not None and type(value["technique"]) is not str)
        or not optional_number(value["scan"], positive=True)
        or type(value["points"]) is not int
        or value["points"] < 1
        or value["scope"] not in ("all", "prefix")
        or not isinstance(labels, list)
        or len(labels) > MAX_EXTRA
        or any(type(label) is not str or not label for label in labels)
        or len(set(labels)) != len(labels)
        or not isinstance(value["context"], dict)
        or set(value["context"]) - set(CONTEXT)
        or not all(scalar(v) for v in value["context"].values())
        or (
            "原始来源 SHA-256" in value["context"]
            and not valid_digest(value["context"]["原始来源 SHA-256"])
        )
    ):
        raise fail()
    if "conditions" in value:
        measurement(value["conditions"])
    return value


def valid_digest(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-fA-F]{64}", value) is not None


def provenance(name, info):
    context = {key: info[key] for key in CONTEXT if key in info and scalar(info[key])}
    # A checksum of the current CSV is not the checksum of the source file
    # from which its curve was originally imported.
    origin = info.get("原始来源 SHA-256")
    if origin is None and info.get("格式") != "VoltLab 原始 CSV/1":
        origin = info.get("SHA-256")
    if valid_digest(origin):
        context["原始来源 SHA-256"] = origin
    else:
        context.pop("原始来源 SHA-256", None)
    curve = info.get("原始曲线名称")
    return (curve if isinstance(curve, str) and curve else str(name)), context


def header_cell(label):
    # Keep the first physical row a spreadsheet-friendly header. The exact
    # auxiliary column label is retained in the descriptor independently.
    return literal(label.replace("\r", " ").replace("\n", " "))


def encode(item, *, partial=False):
    """Export exactly one selected raw curve; current analysis options are absent."""
    name, (kind, x, y, f) = item
    info = getattr(name, "metadata", None) or {}
    headers, arrays = columns(name, x, y, f, kind=kind)
    if (kind == "Z") != (f is not None) or not len(x):
        raise fail()
    if not all(np.isfinite(a).all() for a in arrays) or (f is not None and np.any(f <= 0)):
        raise ValueError("表中存在无效数字或频率")
    scan = getattr(name, "scan", None)
    curve, context = provenance(name, info)
    meta = dict(
        kind=kind,
        curve=curve,
        technique=getattr(name, "technique", None),
        scan=float(scan) if scan else None,
        points=len(x),
        scope="prefix" if partial else "all",
        extra=list(getattr(name, "source", None) or {}),
        context=context,
    )
    if "测量条件" in info:
        meta["conditions"] = measurement(info["测量条件"])
    raw_meta = json.dumps(descriptor(meta), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(raw_meta.encode("utf-8")) > MAX_DESCRIPTOR:
        raise ValueError("原始 CSV 的条件描述过长；请使用 VLT 保存完整记录")
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, lineterminator="\r\n")
    writer.writerow([*(header_cell(h) for h in headers), MARKER])
    if len(stream.getvalue().encode("utf-8-sig")) > MAX_HEADER:
        raise ValueError("原始 CSV 表头过长；请使用 VLT 保存完整记录")
    for i, row in enumerate(zip(*arrays, strict=True)):
        writer.writerow([*(repr(float(v)) for v in row), raw_meta if i == 0 else ""])
    return stream.getvalue().encode("utf-8-sig")


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise fail()
        result[key] = value
    return result


def read(path):
    """Return None for unmarked third-party CSV; never repair a malformed own file."""
    with path.open("rb") as stream:
        first = stream.readline(MAX_HEADER + 1)
        if PREFIX.encode("ascii") not in first:
            return None
        try:
            header = next(csv.reader(io.StringIO(first.decode("utf-8-sig"), newline=""), strict=True))
        except (UnicodeError, csv.Error, StopIteration):
            raise fail() from None
        if not header or not header[-1].startswith(PREFIX):
            return None
        if len(first) > MAX_HEADER or header[-1] != MARKER:
            raise fail()
        stream.seek(0)
        raw = stream.read()
    try:
        rows = csv.reader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if next(rows) != header:
            raise fail()
        first = next(rows)
        if len(first) != len(header):
            raise fail()
        text = first[-1]
        if len(text.encode("utf-8")) > MAX_DESCRIPTOR:
            raise fail()
        meta = descriptor(json.loads(text, object_pairs_hook=_unique))
        kind = meta["kind"]
        headers = [*RAW[kind], *(["f/Hz"] if kind == "Z" else []), *meta["extra"]]
        if header != [*(header_cell(h) for h in headers), MARKER]:
            raise fail()
        values = [[float(s) for s in first[:-1]]]
        for row in rows:
            if len(row) != len(header) or row[-1] or len(values) >= meta["points"]:
                raise fail()
            values.append([float(s) for s in row[:-1]])
        if len(values) != meta["points"]:
            raise fail()
        array = np.asarray(values, dtype=float).T
        if not np.isfinite(array).all():
            raise fail()
        x, y = array[:2]
        f = array[2] if kind == "Z" else None
        if f is not None and np.any(f <= 0):
            raise fail()
    except (
        UnicodeError,
        csv.Error,
        json.JSONDecodeError,
        StopIteration,
        OverflowError,
        TypeError,
        RecursionError,
    ):
        raise fail() from None
    except ValueError as exc:
        # Unify NumPy and numeric conversion errors with the malformed-file error.
        raise fail() from exc
    name = TraceName(path.name)
    name.technique = meta["technique"]
    name.scan = float(meta["scan"]) if meta["scan"] not in (None, "") else None
    name.source = dict(zip(meta["extra"], array[3 if kind == "Z" else 2 :], strict=True))
    name.metadata = dict(
        meta["context"],
        格式="VoltLab 原始 CSV/1",
        原始曲线名称=meta["curve"],
        每通道点数=len(x),
        数据范围="导出片段" if meta["scope"] == "prefix" else "导出全部已载入点",
    )
    name.metadata["SHA-256"] = hashlib.sha256(raw).hexdigest()
    if "conditions" in meta:
        name.metadata["测量条件"] = meta["conditions"]
    return [(name, (kind, x, y, f))]
