"""Import a verified dummy-cell diagnostic into the normal VLT analysis workflow."""

import hashlib
import json
import sqlite3
from pathlib import Path

import numpy as np

from voltlab.acquisition.we1_record import verify
from voltlab.workflow.sessions import Recorder, describe, describe_items, load
from voltlab.workflow.storage.channels import encode, iter_blocks
from voltlab.workflow.storage.publish import publish, staging
from voltlab.workflow.we1_data import items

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
