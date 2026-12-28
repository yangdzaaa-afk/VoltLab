"""An immutable workspace file with a manifest and the same raw chunks as VLT."""

import hashlib
import json
import os
import sqlite3
import struct
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from voltlab import __version__
from voltlab.workflow.storage.channels import (
    create_chunks,
    describe_items,
    encode,
    iter_blocks,
    read_channels,
    reader,
    write_chunks,
)

from . import waveforms

APPLICATION = int.from_bytes(b"VLPR", "big")
VERSION = 1


def _digest(db, manifest, count):
    # Bind each array to its position as well as to the labels, units and settings.
    digest = hashlib.sha256(manifest.encode("utf8"))
    for i, pos, raw in db.execute("select series,pos,raw from chunks order by series,pos"):
        if (
            type(i) is not int
            or not 0 <= i < count
            or type(pos) is not int
            or pos < 0
            or not isinstance(raw, bytes)
        ):
            raise ValueError("项目含有未登记的通道或数据块")
        digest.update(struct.pack("<QQQ", i, pos, len(raw)))
        digest.update(raw)
    waveforms.include_in_digest(db, digest, count)
    return digest.hexdigest()


def _write(db, items, state):
    meta = describe_items(items)
    initial = [0] * len(items)
    lengths = [row[3] for row in meta]
    manifest = encode(
        dict(
            created=datetime.now(timezone.utc).isoformat(timespec="seconds"),
            application=__version__,
            channels=meta,
            workspace=state,
        )
    )
    db.execute("pragma synchronous=FULL")
    db.execute("begin")
    with db:
        db.execute(f"pragma application_id={APPLICATION}")
        db.execute(f"pragma user_version={VERSION}")
        db.execute("create table project(manifest text not null, checksum text not null)")
        create_chunks(db)
        actual = write_chunks(db, meta, initial, iter_blocks(items, initial, lengths))
        if actual != lengths:
            raise ValueError("项目通道保存不完整")
        db.execute("insert into project values (?,?)", (manifest, _digest(db, manifest, len(meta))))


def _publish(temp, destination):
    # Both operations fail atomically if somebody else creates the name while we save.
    if os.name == "nt":
        temp.rename(destination)
    else:
        os.link(temp, destination)


def write(path, items, state):
    """Publish only a committed and successfully re-opened snapshot. Never replace a file."""
    if path.exists():
        raise FileExistsError(path)
    with NamedTemporaryFile(dir=path.parent, prefix=".voltlab-", suffix=".tmp", delete=False) as f:
        temp = Path(f.name)
    try:
        with closing(sqlite3.connect(temp)) as db:
            _write(db, items, state)
        _inspect(temp, decode=False)
        _publish(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def _inspect(path, *, decode):
    with closing(reader(path)) as db:
        if db.execute("pragma application_id").fetchone()[0] != APPLICATION:
            raise ValueError("请选择 VoltLab 项目文件，分析记录请从历史记录打开")
        if db.execute("pragma user_version").fetchone()[0] != VERSION:
            raise ValueError("此版本暂不支持该项目格式")
        records = db.execute("select manifest, checksum from project limit 2").fetchall()
        if len(records) != 1 or not isinstance(records[0][0], str):
            raise ValueError("项目清单缺失或重复")
        manifest, checksum = records[0]
        doc = json.loads(manifest)
        meta = doc["channels"]
        if not isinstance(meta, list) or _digest(db, manifest, len(meta)) != checksum:
            raise ValueError("项目校验失败，文件可能损坏或不完整")
        if decode:
            return read_channels(db, meta), doc["workspace"]


def read(path):
    try:
        return _inspect(path, decode=True)
    except (sqlite3.Error, json.JSONDecodeError, KeyError, TypeError, IndexError, RecursionError) as exc:
        raise ValueError("无法读取项目，请检查文件格式或完整性") from exc
