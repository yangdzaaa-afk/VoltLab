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


def word_blocks(name, count, width):
    for first in range(0, max(1, count), 32768):
        yield _words(name, count, width, first=first)


def _words(name, count, width, *, first=None):
    # Each ADC word <= 6 bytes has an exact integer representation in the VLT.
    parts = []
    for label, values in name.source.items():
        match = WORD.fullmatch(label)
        if match:
            start, stop = map(int, match.groups())
            parts.append((start - 1, stop, values))
    total = count
    if first is not None:
        count = min(count - first, 32768)
    data = np.empty((count, width), dtype=np.uint8)
    offset = 0
    for start, end, values in sorted(parts, key=lambda p: p[0]):
        n = end - start
        if start != offset or not 1 <= n <= 6 or end > width or len(values) != total:
            raise ValueError("样品原码分列不连续")
        if first is not None:
            values = values[first : first + count]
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


def decode_pending(series, partial, reads, word, *, paired=False):
    """Return only whole conversions which preceded ESC, never bytes read during drain."""
    encoded = series.get("window_prefix_hex", "")
    if (
        type(word) is not int
        or word not in ((4, 8, 10) if paired else (2, 3, 4, 5))
        or type(reads) is not int
        or not 1 <= reads <= 640
        or not isinstance(encoded, str)
        or len(encoded) >= 2 * reads * word
    ):
        raise ValueError("未完成采样窗长度无效")
    try:
        full = bytes.fromhex(encoded)
    except ValueError as exc:
        raise ValueError("未完成采样窗的原码格式无效") from exc
    digest = series.get("unfinished_sha256")
    if (
        full.hex() != encoded
        or len(full) % word
        or len(partial) >= word
        or partial.hex() != series.get("partial_hex", "")
        or series.get("partial_bytes", 0) != len(partial)
        or type(series.get("received")) is not int
        or type(series.get("conversions")) is not int
        or series["conversions"] != series["received"] * reads + len(full) // word
        or digest is not None
        and (not (full or partial) or sha256(full + partial).hexdigest() != digest)
    ):
        raise ValueError("未完成采样窗的原码、计数或摘要不符")
    return full


def pending_window(trace):
    from voltlab.acquisition import trailer
    from voltlab.acquisition.decoders.paired_adc import conversion_width, primary_mode

    series = trace.get("series", {})
    if "unfinished_sha256" not in series:
        return b""
    spec = series.get("spec")
    if (
        not isinstance(spec, dict)
        or spec.get("method") not in ("CV", "LSV", "i-t", "CA", "CC", "STEP")
        or type(spec.get("mode")) is not int
        or not isinstance(series["unfinished_sha256"], str)
    ):
        raise ValueError("未完成采样窗的参数异常")
    method, mode = spec["method"], spec.get("wire_mode", spec["mode"])
    if type(mode) is not int or primary_mode(method, mode) != spec["mode"]:
        raise ValueError("未完成采样窗与通道模式不符")
    try:
        word = conversion_width(method, mode)
    except KeyError:
        raise ValueError("未完成采样窗模式无效") from None
    partial = trailer.inspect_sample(trace).interrupted
    return (
        decode_pending(series, partial, spec.get("reads", 1), word, paired=mode != spec["mode"]) + partial
    )


def verify(items):
    name = items[0][0]
    expected = (name.metadata or {}).get(FIELD)
    if expected is None:
        return
    if getattr(name, "technique", None) in ("i-t", "CV", "LSV", "CA", "CC", "STEP"):
        pending_window(name.metadata.get("样品采集核查", {}))
    digest = sha256()
    if getattr(name, "technique", None) == "SSF":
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
        streamed = name.technique in ("i-t", "OCPT") and len(items) == 1 and width <= 10
        noise = name.technique == "ECN"
        if noise and (len(items) not in (1, 2) or width != 5 * len(items)):
            raise ValueError("ECN 原码字宽与通道数不一致")
        bulk = name.technique == "BE" and name.metadata.get("电解阶段")
        if not (streamed or noise or bulk) and width * total > 128 * 1024 * 1024:
            raise ValueError("样品原码总长度异常")
        if noise:
            # Synchronous channels duplicate the raw frame, never concatenate them.
            count = len(items[0][1][1])
            for channel, (_, time, _, _) in items:
                if len(time) != count or channel.metadata.get(FIELD) != expected:
                    raise ValueError("ECN 同步通道的点数或原码摘要不一致")
                digest = sha256()
                for block in word_blocks(channel, count, width):
                    digest.update(block)
                if digest.hexdigest() != expected:
                    raise ValueError("样品原码摘要与采集时不符")
        elif streamed:
            for block in word_blocks(name, total, width):
                digest.update(block)
        elif name.metadata.get("样品采集核查", {}).get("series", {}).get("spec", {}).get("method") in (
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
        elif bulk:
            # Each phase uses a separate clock, group size and byte width.
            for nm, (_, x, _, _) in items:
                size = nm.metadata["每点字节数"]
                if type(size) is not int or not 3 <= size <= 60:
                    raise ValueError("BE 原始记录窗长度异常")
                for block in word_blocks(nm, len(x), size):
                    digest.update(block)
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
    if getattr(name, "technique", None) in ("CV", "LSV", "i-t"):
        from voltlab.experiments import continuous_pause

        continuous_pause.verify(name)
    if getattr(name, "technique", None) == "CV":
        from voltlab.experiments import cv_reverse, sample_route

        cv_reverse.verify_record(name, items[0][1][1], sample_route.scan_bounds)
    if getattr(name, "technique", None) in ("i-t", "BE"):
        from . import run_control

        run_control.verify(items)
