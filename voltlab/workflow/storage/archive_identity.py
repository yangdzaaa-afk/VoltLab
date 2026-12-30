"""Ownership markers and canonical paths for managed acquisition archives."""

import hashlib
import json
import os
import re
import stat
import uuid
from pathlib import Path

from .recovery import record_reader

_AUTO_NAME = re.compile(r"\d{8}-\d{6}-[0-9a-f]{10}\.vlt")
_ARCHIVE_ID = re.compile(r"[0-9a-f]{32}")
_SIDECARS = ("-journal", "-wal", "-shm")


def _linked(path):
    return path.is_symlink() or getattr(path, "is_junction", lambda: False)()


def _canonical_directory(path):
    path = Path(path).absolute()
    if not path.is_dir() or _linked(path) or path.resolve(strict=True) != path:
        raise ValueError("自动归档目录已移动或不是原目录")
    return path


def mark_managed(db, path, root, source, *, temporary_id=None):
    """Mark new app-generated live acquisitions, never imports or user exports."""
    if source not in ("capture", "instrument") or not _AUTO_NAME.fullmatch(path.name) or root is None:
        return
    try:
        root = _canonical_directory(root)
    except (OSError, ValueError):
        return
    if path.absolute().parent != root or path.resolve(strict=True) != path.absolute():
        return
    if temporary_id is not None and (
        not isinstance(temporary_id, str) or not _ARCHIVE_ID.fullmatch(temporary_id)
    ):
        raise ValueError("临时记录标识无效")
    db.execute("create table archive_identity(id text primary key, name text not null)")
    db.execute("insert into archive_identity values (?,?)", (temporary_id or uuid.uuid4().hex, path.name))
    if temporary_id is not None:
        db.execute("create table archive_retention(mode text not null)")
        db.execute("insert into archive_retention values ('temporary')")


def _stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or _linked(path):
        raise ValueError("不是普通的 VLT 文件")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _sidecars(path):
    return any(os.path.lexists(path.with_name(path.name + suffix)) for suffix in _SIDECARS)


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _record_identity(path):
    with record_reader(path) as db:
        if not db.execute(
            "select 1 from sqlite_master where type='table' and name='archive_identity'"
        ).fetchone():
            return None
        records = db.execute("select id,name from archive_identity").fetchall()
        if len(records) != 1:
            raise ValueError("自动归档标识无效")
        key, name = records[0]
        if not isinstance(key, str) or not _ARCHIVE_ID.fullmatch(key):
            raise ValueError("自动归档标识无效")
        if not isinstance(name, str) or not _AUTO_NAME.fullmatch(name):
            raise ValueError("自动归档文件名无效")
        source, state, meta = db.execute("select source,state,meta from run").fetchone()
        # A manual stage snapshot is never the app's auto-retired original,
        # even if a future exporter mistakenly leaves an ownership marker.
        if any(
            len(row) > 6 and isinstance(row[6], dict) and row[6].get("阶段快照") is True
            for row in json.loads(meta)
        ):
            return None
        return key, name, source, state


def _owned_terminal(path, root):
    if not _AUTO_NAME.fullmatch(path.name):
        return None
    try:
        root = _canonical_directory(root)
    except (OSError, ValueError):
        return None
    if path.parent != root or _linked(path) or _sidecars(path) or path.resolve(strict=True) != path:
        return None
    stamp = _stamp(path)
    identity = _record_identity(path)
    if (
        not identity
        or identity[1] != path.name
        or identity[2] not in ("capture", "instrument")
        or identity[3] not in ("complete", "stopped")
    ):
        return None
    if not _check_unchanged(path, stamp):
        return None
    return stamp, identity


def _check_unchanged(path, stamp):
    return not _sidecars(path) and _stamp(path) == stamp


def _restore_quarantine(quarantine, original):
    # Non-overwriting publication. If recovery is blocked, the hidden copy
    # remains at its reported path, never recursively delete the directory.
    if os.name == "nt":
        quarantine.rename(original)
    else:
        os.link(quarantine, original, follow_symlinks=False)
    if os.path.lexists(quarantine):
        quarantine.unlink()
