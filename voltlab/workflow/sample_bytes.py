"""Compare stored source bytes with the stream before floating-point decoding.

The digest detects recording damage. Old records without it still use their
method-specific evidence. Snapshots and interrupted prefixes are never
compared against the full stream.
"""

import re
from hashlib import sha256

import numpy as np

FIELD = "已存原码 SHA-256"
WORD = re.compile(r"原码字节 ([0-9]+)–([0-9]+) / LE")


def _words(name, count, width):
    # Each ADC word <= 6 bytes has an exact integer representation in the VLT.
    parts = []
    for label, values in name.source.items():
        match = WORD.fullmatch(label)
        if match:
            start, stop = map(int, match.groups())
            parts.append((start - 1, stop, values))
    data = np.empty((count, width), dtype=np.uint8)
    offset = 0
    for start, end, values in sorted(parts, key=lambda p: p[0]):
        n = end - start
        if start != offset or not 1 <= n <= 6 or end > width or len(values) != count:
            raise ValueError("样品原码分列不连续")
        if (
            not np.all(np.isfinite(values))
            or np.any(values < 0)
            or np.any(values >= 1 << (8 * n))
            or np.any(values != np.trunc(values))
        ):
            raise ValueError("样品原码超出字节范围")
        data[:, start:end] = np.asarray(values, dtype="<u8").view(np.uint8).reshape(count, 8)[:, :n]
        offset = end
    if offset != width:
        raise ValueError("样品原码字节未收齐")
    return data


def verify(items):
    name = items[0][0]
    expected = (name.metadata or {}).get(FIELD)
    if expected is None:
        return
    digest = sha256()
    if getattr(name,"technique",None) == "SSF":
        from .ssf_sample import frames

        for raw in frames(name, len(items[0][1][1])):
            digest.update(raw)
    elif getattr(name, "frames", None):
        for raw in name.frames:
            digest.update(raw)
    else:
        width = name.metadata["每点字节数"]
        if type(width) is not int or not 1 <= width <= 65536 * 5:
            raise ValueError("样品原码列宽无效")
        total = sum(len(x) for _, (_, x, _, _) in items)
        if width * total > 128 * 1024 * 1024:
            raise ValueError("样品原码总长度异常")
        if name.metadata.get("样品采集核查", {}).get("series", {}).get("spec", {}).get("method") in (
            "ECN",
            "SWV",
            "ACV",
            "SHACV",
            "DPA",
            "DDPA",
        ):
            # All derived channels came from one frame, unlike a CP hold.
            digest.update(_words(name, len(items[0][1][1]), width))
        elif name.technique == "PSA":
            # Deposition and stripping occupy consecutive blocks of different widths.
            for nm, (_, x, _, _) in items:
                size = nm.metadata["每点字节数"]
                if type(size) is not int or size not in (4, 5):
                    raise ValueError("PSA 原码字宽不符")
                digest.update(_words(nm, len(x), size))
        elif name.metadata.get("电解阶段") and name.technique == "BE":
            # Each phase uses a separate clock, group size and byte width.
            for nm, (_, x, _, _) in items:
                size = nm.metadata["每点字节数"]
                if type(size) is not int or not 3 <= size <= 60 or size * len(x) > 128 * 1024 * 1024:
                    raise ValueError("BE 原始记录窗长度异常")
                digest.update(_words(nm, len(x), size))
        elif len(items) == 1:
            digest.update(_words(name, total, width))
        else:
            # CP potential and hold-current channels interleave on the wire.
            data = np.empty((total, width), dtype=np.uint8)
            seen = np.zeros(total, dtype=bool)
            for nm, (_, x, _, _) in items:
                order = nm.source["接收序号"]
                if (
                    len(order) != len(x)
                    or np.any(order < 1)
                    or np.any(order > total)
                    or np.any(order != np.trunc(order))
                ):
                    raise ValueError("样品原码顺序异常")
                ix = order.astype(np.int64) - 1
                data[ix] = _words(nm, len(x), width)
                seen[ix] = True
            if not np.all(seen):
                raise ValueError("样品原码序号缺失或重复")
            digest.update(data)
    if digest.hexdigest() != expected:
        raise ValueError("样品原码摘要与采集时不符")
