"""Local retention policy: disabling archives never disables recovery writes."""

import json
import os
import sqlite3
import uuid
from pathlib import Path
from tempfile import mkdtemp

from . import archive_identity as archive
from .publish import publish, staging
from .recovery import record_reader

_PROFILE = "record-preferences.json"
_PROTECTED = set()


def profile(root):
    path = Path(root) / _PROFILE
    try:
        if not os.path.lexists(path):
            return dict(autoKeep=True, warning="")
        if archive._linked(path) or path.stat().st_size > 4096:
            raise ValueError("无效的记录设置文件")
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or set(data) != {"autoKeep"} or type(data["autoKeep"]) is not bool:
            raise ValueError("无效的自动保留设置")
        return dict(autoKeep=data["autoKeep"], warning="")
    except (OSError, ValueError, UnicodeError):
        # Broken settings never make a record disposable.
        return dict(autoKeep=True, warning="记录设置无法读取，已按安全默认开启自动保留")


def set_profile(root, value):
    if type(value) is not bool:
        raise ValueError("请选择开启或关闭自动保留")
    root = Path(root).absolute()
    root.mkdir(parents=True, exist_ok=True)
    root = archive._canonical_directory(root)
    path = root / _PROFILE
    if archive._linked(path) or (path.exists() and not path.is_file()):
        raise ValueError("记录设置不是普通文件")
    # An app-owned single setting is atomically replaced; never write through
    # a linked settings file. A crash keeps either the old or new setting.
    draft = root / (".record-preferences-" + uuid.uuid4().hex + ".tmp")
    try:
        with draft.open("x", encoding="utf-8") as f:
            json.dump(dict(autoKeep=value), f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(draft, path)
    finally:
        if draft.exists():
            draft.unlink()
    return profile(root)


def new_temporary_id(root, folder, settings, *, destination=None):
    """Freeze at acquisition creation, not at the first sample or at close."""
    if destination is not None or settings.get("batch"):
        # Existing sequence manifests explicitly retain each run. Deleting a
        # referenced sample would invalidate the saved experiment sequence.
        return None
    try:
        root = archive._canonical_directory(root)
        if Path(folder).absolute() != root or profile(root)["autoKeep"]:
            return None
    except (OSError, ValueError):
        return None
    return uuid.uuid4().hex


def _marker(db):
    if not db.execute(
        "select 1 from sqlite_master where type='table' and name='archive_retention'"
    ).fetchone():
        return None
    if db.execute("select mode from archive_retention").fetchall() != [("temporary",)]:
        return None
    rows = db.execute("select id,name from archive_identity").fetchall()
    if len(rows) != 1:
        return None
    key, name = rows[0]
    if not isinstance(key, str) or not archive._ARCHIVE_ID.fullmatch(key):
        return None
    if not isinstance(name, str) or not archive._AUTO_NAME.fullmatch(name):
        return None
    return key, name


def _owned_marker(db, path, root):
    marker = _marker(db)
    if marker is None:
        return None
    try:
        root = archive._canonical_directory(root)
    except (OSError, ValueError):
        return None
    path = Path(path).absolute()
    if path.parent != root or marker[1] != path.name or archive._linked(path):
        return None
    return marker


def _kept(root, key):
    root = Path(root).absolute()
    if (root, key) in _PROTECTED:
        return True
    folder = root / ".retained"
    if not os.path.lexists(folder):
        return False
    try:
        folder = archive._canonical_directory(folder)
        # An unexpected marker is conservative: don't clean the source.
        return os.path.lexists(folder / (key + ".json"))
    except (OSError, ValueError):
        return True


def temporary_label(db, path, root):
    """Show a temporary recovery label only for an actual managed original."""
    try:
        marker = _owned_marker(db, path, root)
        return bool(marker and not _kept(root, marker[0]))
    except (OSError, ValueError, sqlite3.DatabaseError):
        return False


def preserve(path, root):
    """A successful explicit whole-record copy/project save protects the original."""
    path, root = Path(path).absolute(), Path(root).absolute()
    try:
        with record_reader(path) as db:
            marker = _owned_marker(db, path, root)
        if not marker:
            return
        key, name = marker
        # Keep in memory too, even if the policy receipt cannot be written.
        _PROTECTED.add((root, key))
        folder = root / ".retained"
        folder.mkdir(exist_ok=True)
        folder = archive._canonical_directory(folder)
        receipt = folder / (key + ".json")
        if not os.path.lexists(receipt):
            with staging(receipt) as temp:
                temp.write_text(json.dumps(dict(id=key, name=name)), encoding="utf-8")
                publish(temp, receipt)
    except (OSError, ValueError, sqlite3.DatabaseError):
        # This bookkeeping is never a reason to lose the just-saved result.
        return


def _normal_metadata(source, state, rows):
    """Do not infer a normal stop merely from a VLT 'stopped' state."""
    if state not in ("complete", "stopped") or not rows:
        return False
    for row in rows:
        if len(row) < 7 or not isinstance(row[6], dict):
            return False
        details = row[6]
        finish = details.get("接收状态")
        reason = details.get("恢复提示")
        if details.get("阶段快照"):
            return False
        if source == "instrument":
            if details.get("退出序列") != "已发送" or details.get("端口关闭") is not True or reason:
                return False
            if state == "complete" and finish not in ("已收齐", "已完成"):
                return False
            if state == "stopped" and finish not in ("手动停止", "已停止"):
                return False
        elif source == "capture":
            if state == "complete" and (finish != "收齐预期字节" or reason):
                return False
            if state == "stopped" and (
                finish not in ("手动停止", "异常截断") or reason != "已手动结束离线接收"
            ):
                return False
        else:
            return False
    return True


def candidate(path, root, key):
    """Return the exact file identity eligible for explicit discard, else None."""
    path, root = Path(path).absolute(), Path(root).absolute()
    try:
        owned = archive._owned_terminal(path, root)
        if owned is None or owned[1][0] != key or _kept(root, key):
            return None
        stamp, _ = owned
        with record_reader(path) as db:
            if _owned_marker(db, path, root) != (key, path.name):
                return None
            source, state, meta = db.execute("select source,state,meta from run").fetchone()
            if not _normal_metadata(source, state, json.loads(meta)):
                return None
        return stamp if archive._check_unchanged(path, stamp) else None
    except (OSError, ValueError, TypeError, IndexError, sqlite3.DatabaseError):
        return None


def discard_owned(path, root, key, expected):
    """Explicit, normal-close cleanup. Caller provides a previously captured ID/stamp.

    Never scan or age-delete records. On a race, keep the quarantined contents
    or restore without overwriting the original path.
    """
    path, root = Path(path).absolute(), Path(root).absolute()
    if expected is None or candidate(path, root, key) != expected:
        return False
    folder = quarantine = None
    try:
        digest = archive._digest(path)
        if candidate(path, root, key) != expected:
            return False
        folder = Path(mkdtemp(dir=root, prefix=".voltlab-discard-"))
        quarantine = folder / path.name
        path.rename(quarantine)
        if (
            archive._stamp(quarantine)[:4] != expected[:4]
            or archive._digest(quarantine) != digest
            or archive._sidecars(path)
            or _kept(root, key)
        ):
            raise ValueError("临时记录已变更，未放弃")
        quarantine.unlink()
        return True
    except (OSError, ValueError):
        if quarantine is not None and os.path.lexists(quarantine):
            try:
                archive._restore_quarantine(quarantine, path)
            except OSError:
                # Keep a failed recovery visible when possible, without ever
                # overwriting a replacement or recursively deleting it.
                try:
                    archive._stamp(quarantine)
                    recovery = root / ("Recovery-" + key + "-" + uuid.uuid4().hex[:8] + ".vlt")
                    archive._restore_quarantine(quarantine, recovery)
                except (OSError, ValueError):
                    pass
        return False
    finally:
        if folder is not None:
            try:
                folder.rmdir()
            except OSError:
                pass
