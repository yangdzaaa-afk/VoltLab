"""Raw columns shared by incremental recordings and complete workspace snapshots."""

import json
import mmap
import sqlite3
import zlib
from tempfile import SpooledTemporaryFile

import numpy as np

from voltlab.data import TraceName, phases
from voltlab.workflow.components import group_labels
from voltlab.workflow.prefix import visible_name

from . import long_rows, waveforms, window_log


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def reader(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=3)
    db.execute("pragma trusted_schema=OFF")
    db.execute("pragma query_only=ON")
    db.execute("begin")
    return db


def _sample_scan(technique, k, meta):
    return (
        k == "E"
        and technique in ("CV", "LSV")
        and isinstance(meta, dict)
        and meta.get("格式") == "VoltLab 样品 USB"
        and meta.get("原码来源") in ("sample-usb", "sample-transport-replay")
    )


def _column_count_ok(labels, technique, k, meta):
    if len(labels) <= 128:
        return True
    # Slow fixed sweeps preserve ten five-byte conversions per mV, up
    # to 64 mV per point. Only the actual ADC columns get this allowance.
    if not _sample_scan(technique, k, meta):
        return False
    size = meta.get("每点字节数")
    if type(size) is not int or not 50 <= size <= 3200 or size % 50:
        return False
    required = {f"原码字节 {i + 1}–{i + 5} / LE" for i in range(0, size, 5)}
    return len(labels) <= len(required) + 128 and required.issubset(labels)


def describe_items(items, *, planned=None):
    meta = []
    for index, (n, (k, x, y, f)) in enumerate(items):
        separate = type(planned) is tuple and (
            phases.phased(n)
            or phases.sample_hold(n)
            or phases.sample_stripping(n)
            or phases.sample_electrolysis(n)
            or (getattr(n, "metadata", None) or {}).get("采集入口") == "we1-live"
        )
        length = planned[index] if separate else planned
        extra = getattr(n, "source", None) or {}
        cols = (2 if f is None else 3) + len(extra)
        if (
            (
                len(x) < 2
                if length is None
                else type(length) is not int or length < max(1 if separate else 2, len(x))
            )
            or len(x) != len(y)
            or (k == "Z") != (f is not None)
            or (f is not None and len(f) != len(x))
            or not _column_count_ok(extra, getattr(n, "technique", None), k, getattr(n, "metadata", None))
            or any(len(v) != len(x) for v in extra.values())
        ):
            raise ValueError("记录列数量或长度异常")
        waveforms.check(waveforms.width(getattr(n, "metadata", None)), getattr(n, "frames", None), len(x))
        meta.append(
            (
                str(n),
                getattr(n, "scan", None),
                k,
                len(x) if length is None else length,
                cols,
                getattr(n, "technique", None),
                getattr(n, "metadata", None),
                list(extra),
            )
        )
    return meta


def restore_usb_volts(name):
    """0.23 and pre-fix 0.24 used the rounded ADC count in the voltage column."""
    from voltlab.acquisition.decoders.adc import single, word

    meta = name.metadata or {}
    label = "ADC 校正电压 / V"
    if meta.get("格式") != "VoltLab USB" or "ADC 电压列版本" in meta or label not in name.source:
        return
    width = meta.get("每点字节数")
    if type(width) is not int or width not in (4, 5):
        raise ValueError("旧版 USB 记录缺少采样字宽，无法确认校正电压")
    raw = name.source.get(f"原码字节 1–{width} / LE")
    div, z, g, scale = (meta.get(k) for k in ("累积除数", "ADC 零点 / V", "ADC 增益", "ADC 满标度 / V"))
    if (
        raw is None
        or not all(type(v) in (float, int) for v in (div, z, g, scale))
        or not 1 <= div <= 2**32
        or not abs(z) < 0.12
        or not 0.95 < g < 1.05
        or scale != 10
        or np.any(raw < 0)
        or np.any(raw >= 2 ** (8 * width))
        or not np.all(raw == np.floor(raw))
    ):
        raise ValueError("旧版 USB 记录缺少有效原码或换算参数")
    counts = np.array([word(int(a).to_bytes(width, "little")) for a in raw])
    if not np.array_equal(counts, name.source[label]):
        raise ValueError("旧版 USB 辅助列和原码不一致，请核实数据")
    volts = np.array(
        [
            single(single((float(c) / single(div) - 32768) * scale / 32768 - single(z)) / single(g))
            for c in counts
        ]
    )
    name.source[label] = volts
    name.metadata = dict(meta, ADC电压说明="按旧记录的原码、累积除数、零点和增益重算，原文件未改动")
    name.metadata["ADC 电压列版本"] = 1


def _finite_values(raw):
    # Bound the boolean scratch array even when reopening several million points.
    values = np.frombuffer(raw, dtype="<f8")
    for start in range(0, len(values), 262144):
        if not np.isfinite(values[start : start + 262144]).all():
            raise ValueError("记录包含非有限数值")


def _read_matrix(chunks, series, cols, current, keep, *, paged=False):
    """Validate the entire recording, retaining only the requested numerical prefix."""
    width = 8 * cols
    if not paged:
        saved = bytearray()
        received = _copy_chunks(chunks, series, width, current, keep, saved.extend)
        return np.frombuffer(saved, dtype="<f8").reshape(-1, cols), received
    with SpooledTemporaryFile(max_size=long_rows.BLOCK_BYTES) as saved:
        received = _copy_chunks(chunks, series, width, current, keep, saved.write)
        if saved.tell() > long_rows.BLOCK_BYTES:
            saved.flush()
            data = mmap.mmap(saved.fileno(), 0, access=mmap.ACCESS_WRITE)
        else:
            saved.seek(0)
            data = bytearray(saved.read())
        return np.frombuffer(data, dtype="<f8").reshape(-1, cols), received


def _copy_chunks(chunks, series, width, current, keep, write):
    tail = bytearray()
    received = 0
    for at, raw, crc in chunks:
        if at != received or not raw or len(raw) % width:
            raise ValueError("数据不连续或分块不完整")
        if current and zlib.crc32(raw) != crc:
            raise ValueError(f"第 {series + 1} 条记录从第 {at + 1} 点起的数据块校验失败")
        received += len(raw) // width
        if keep is None or received <= keep:
            _finite_values(raw)
            write(raw)
            continue
        if at < keep:
            write(memoryview(raw)[: (keep - at) * width])
        # A mark may fall inside a chunk. Check even the hidden rows and
        # coalesce small commits without keeping a copy of the entire tail.
        if len(raw) >= 65536:
            _finite_values(raw)
        else:
            tail.extend(raw)
            if len(tail) >= 65536:
                _finite_values(tail)
                tail.clear()
    _finite_values(tail)
    return received


def read_channels(
    db,
    rows,
    *,
    complete=True,
    current=True,
    counts=None,
    recording=False,
    single_input=False,
    frame_input=False,
    adc_origin=None,
    split=False,
    independent=False,
):
    """Decode exactly the requested prefixes after validating all recorded chunks."""
    result = []
    query = (
        "select pos,raw,crc from chunks where series=? order by pos"
        if current
        else "select pos,raw,null from chunks where series=? order by pos"
    )
    shared_windows = {}
    for i, (label, rate, k, n, cols, *extra) in enumerate(rows):
        name = TraceName(label)
        name.scan = rate
        name.technique = extra[0] if extra else None
        name.metadata = extra[1] if len(extra) > 1 and isinstance(extra[1], dict) else None
        # Early USB resistor recordings stored the list hint in V/s. Only
        # correct that field when both original mV/s settings agree.
        meta = name.metadata or {}
        window_log.read(db, i, meta)
        check = meta.get("检查设置")
        speed = meta.get("扫速 / (mV/s)")
        if (
            k == "E"
            and meta.get("格式") == "VoltLab USB"
            and meta.get("内置电阻") is True
            and isinstance(check, dict)
            and type(speed) is int
            and speed > 0
            and speed == check.get("rate")
            and rate == speed / 1000
        ):
            name.scan = speed
        labels = extra[2] if len(extra) > 2 else []
        primary = 3 if k == "Z" else 2
        separate = independent or (split and recording and phases.phased(name))
        if (
            not isinstance(labels, list)
            or not all(isinstance(v, str) for v in labels)
            or not _column_count_ok(labels, name.technique, k, meta)
            or len(labels) != len(set(labels))
            or cols != primary + len(labels)
            or not isinstance(n, int)
            or n < (1 if separate else 2)
        ):
            raise ValueError("记录通道或长度异常")
        keep = None
        if counts is not None:
            keep = counts[i]
            if type(keep) is not int or not (0 if separate else 2) <= keep <= n:
                raise ValueError("此时尚无完整数据点，请恢复设置到全部数据")
        arr, received = _read_matrix(
            db.execute(query, (i,)),
            i,
            cols,
            current,
            keep,
            paged=name.technique in ("i-t", "BE", "OCPT", "ECN")
            and meta.get("格式") == "VoltLab 样品 USB",
        )
        one = (
            single_input
            and recording
            and not complete
            and counts is None
            and (len(rows) == 1 or len(rows) == len(group_labels(name.technique, k)))
            and (
                (k == "V" and name.technique == "OCPT")
                or (
                    k == "t"
                    and name.technique == "ECN"
                    and (name.metadata or {}).get("断夹电流输入") is True
                )
                or (
                    k in ("E", "t", "C", "ZE", "ZT", "Z")
                    and ((name.metadata or {}).get("内置电阻") is True
                         or (name.metadata or {}).get("外接阻抗") is True
                         and name.technique in ("IMP", "IMPE", "IMPT"))
                )
            )
            and (name.metadata or {}).get("格式") == "VoltLab USB"
        )
        # The inspector can show one complete reading after a trip
        # or a manual stop. Never use it as a curve or a completed run.
        one = one or (
            adc_origin is not None
            and recording
            and not complete
            and counts is None
            and len(rows) == 1
            and (
                (k == "E" and name.technique in ("CV", "LSV"))
                or (k == "t" and name.technique in ("i-t", "CA", "STEP"))
                or (k == "C" and name.technique == "CC")
                or (k == "V" and name.technique in ("CP", "CPCR", "ISTEP"))
            )
            and meta.get("格式") == "VoltLab 样品 USB"
            and meta.get("原码来源") == adc_origin
        )
        # A stopped sample impedance run can contain a single complete complex
        # reading. This permits the history/receipt paths only, never a curve.
        one = one or (
            single_input
            and recording
            and not complete
            and counts is None
            and (
                len(rows) == 1
                and name.technique == "IMP"
                and k == "Z"
                or (name.technique, k) in (("IMPE", "ZE"), ("IMPT", "ZT"))
                and len(rows) == len(group_labels(name.technique, k))
            )
            and meta.get("格式") == "VoltLab 样品 USB"
            and meta.get("原码来源") == "sample-usb"
            and waveforms.width(meta) is not None
        )
        one = one or (
            frame_input
            and recording
            and not complete
            and counts is None
            and len(rows) == 1
            and ((k == "t" and name.technique == "i-t") or (k == "E" and name.technique in ("CV", "LSV")))
            and (name.metadata or {}).get("格式") == "VoltLab USB 合成原码"
            and (name.metadata or {}).get("合成采集帧") is True
        )
        if not separate and received < (1 if one else 2):
            raise ValueError("记录尚不足两个点")
        if received > n or (complete and received != n):
            raise ValueError("记录长度与清单不匹配")
        if keep is not None and keep > received:
            raise ValueError("此时尚无完整数据点，请恢复设置到全部数据")
        size = waveforms.width(name.metadata)
        if size is not None:
            paged = k == "ZT" and name.technique == "IMPT" and meta.get("分块原始窗") is True
            name.frames = waveforms.read(db, i, received, size, shared=shared_windows if paged else None)
            if keep is not None:
                name.frames = name.frames[:keep]
        if len(arr) < n:
            # A variable-length channel can have a protective cap, not a predicted
            # endpoint. Retain the unknown plan length on partial reopening.
            endpoint = (
                (
                    name.technique == "BE"
                    and separate
                    and meta.get("结束方式") == "实测电流比/累计电量截止"
                    and meta.get("保护点数") == n
                    and meta.get("计划点数") is None
                )
                or (
                    name.technique == "PSA"
                    and separate
                    and (
                        meta.get("结束方式") == "包边界终止标记"
                        or phases.sample_stripping(name)
                        and meta.get("结束方式") == "沉积时间"
                    )
                    and meta.get("保护点数") == n
                    and meta.get("计划点数") is None
                )
                or (
                    name.technique == "CP"
                    and separate
                    and meta.get("恒流段保护点数") == n
                    and meta.get("计划点数") is None
                )
                or (
                    name.technique == "i-t"
                    and separate
                    and meta.get("结束方式") == "累计电量或最长时长截止"
                    and meta.get("最长采样点数") == n
                    and meta.get("计划点数") is None
                )
                or (
                    name.technique == "IMPT"
                    and meta.get("外接阻抗") is True
                    and meta.get("定时策略") == "native-timed-window"
                    and meta.get("保护窗数") == n
                    and meta.get("计划点数") is None
                )
            )
            # Both interrupted scans and a bookmarked prefix of a completed
            # adaptive sweep may be shorter than the reserved frequency grid.
            if (
                name.technique == "IMP"
                and meta.get("原码来源") in ("sample-usb", "sample-transport-replay")
                and meta.get("自动量程") is True
                and meta.get("计划点数") is None
                and type(meta.get("频点上限")) is int
                and (meta["频点上限"] == n or counts is not None and meta["频点上限"] >= n)
            ):
                endpoint = True
            # Flexible sample records replace the channel length with the
            # final count on disk. Cutting to a timestamp must not turn that
            # count into an advance prediction.
            if counts is not None and meta.get("原码来源") in ("sample-usb", "sample-transport-replay"):
                if name.technique == "IMPT" and meta.get("定时策略") == "native-timed-window":
                    guard = meta.get("保护窗数")
                elif phases.sample_stripping(name):
                    guard = meta.get("保护点数")
                elif phases.sample_electrolysis(name) and meta.get("电解阶段") == "正式电解":
                    guard = meta.get("保护点数")
                elif name.technique == "CP" and meta.get("通道") == "恒流电位":
                    guard = meta.get("恒流段保护点数")
                elif name.technique == "i-t" and meta.get("结束方式") == "累计电量或最长时长截止":
                    guard = meta.get("最长采样点数")
                else:
                    guard = None
                if type(guard) is int and guard >= n and meta.get("计划点数") is None:
                    endpoint = True
            name.metadata = dict(
                name.metadata or {}, 已记录点数=len(arr), 计划点数=None if endpoint else n
            )
        name.source = {key: arr[:, j] for j, key in enumerate(labels, primary)}
        restore_usb_volts(name)
        if recording:
            name = visible_name(name, len(arr), bookmark=counts is not None)
        result.append((name, (k, arr[:, 0], arr[:, 1], arr[:, 2] if k == "Z" else None)))
    return result


def create_chunks(db):
    db.execute(
        "create table chunks(series integer,pos integer,raw blob,crc integer,primary key(series,pos))"
    )


def write_chunks(db, meta, counts, blocks):
    next_counts = counts.copy()
    for i, pos, matrix, *extra in blocks:
        if not 0 <= i < len(meta) or next_counts[i] != pos:
            raise ValueError("记录块顺序或通道不符")
        a = np.asarray(matrix, dtype="<f8", order="C")
        if a.ndim != 2 or not len(a) or a.shape[1] != meta[i][4] or not np.isfinite(a).all():
            raise ValueError("通道数或记录值异常")
        if pos + len(a) > meta[i][3]:
            raise ValueError("记录超过计划点数")
        if len(extra) > 1:
            raise ValueError("记录块含有额外的采样窗")
        frames = extra[0] if extra else None
        waveforms.check(
            waveforms.width(meta[i][6]) if len(meta[i]) > 6 else None, frames, len(a), start=pos
        )
        raw = a.tobytes()
        db.execute("insert into chunks values (?,?,?,?)", (i, pos, raw, zlib.crc32(raw)))
        if frames is not None:
            waveforms.add(db, i, pos, frames)
        next_counts[i] += len(a)
    return next_counts


def iter_blocks(source, previous, counts):
    for i, ((name, (_, x, y, f)), at, end) in enumerate(zip(source, previous, counts)):
        if end <= at:
            continue
        # Limit temporary allocations even on a full-rate catch-up.
        arrays = (
            [x, y] + ([f] if f is not None else []) + list((getattr(name, "source", None) or {}).values())
        )
        for j in range(at, end, 32768):
            stop = min(end, j + 32768)
            block = i, j, np.column_stack([a[j:stop] for a in arrays])
            frames = getattr(name, "frames", None)
            yield block if frames is None else (*block, frames[j:stop])
