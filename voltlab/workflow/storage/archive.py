"""Keep one durable raw record when the user saves a managed acquisition elsewhere.

The ordinary VLT copy command remains non-destructive. Only a record explicitly
marked as an automatically managed acquisition can be retired by this service.
"""

import hashlib
import json
import os
import sqlite3
from pathlib import Path
from tempfile import mkdtemp

from .archive_identity import (
    _AUTO_NAME,
    _canonical_directory,
    _check_unchanged,
    _digest,
    _linked,
    _owned_terminal,
    _record_identity,
    _restore_quarantine,
    _sidecars,
    _stamp,
)
from .publish import publish, staging
from .recovery import record_reader


def _logical_digest(path):
    # Backup may legitimately change SQLite page/header bytes. Verify the
    # complete contents (including raw blobs, their checksums and revisions)
    # before allowing the managed original to disappear.
    digest = hashlib.sha256()
    with record_reader(path) as db:
        digest.update(str(db.execute("pragma user_version").fetchone()[0]).encode())
        for line in db.iterdump():
            digest.update(line.encode("utf-8"))
            digest.update(b"\n")
    return digest.hexdigest()


def can_move(path, root):
    """Cheap, read-only eligibility for the explicit desktop choice."""
    try:
        return _owned_terminal(Path(path).absolute(), root) is not None
    except (OSError, ValueError, sqlite3.DatabaseError):
        return False


def _eligible(path, root):
    owned = _owned_terminal(path, root)
    if owned is None:
        return None
    stamp, identity = owned
    digest = _digest(path)
    content = _logical_digest(path)
    if _stamp(path) != stamp or _sidecars(path):
        return None
    return stamp, digest, identity, content


def _receipt_directory(root, *, create=False):
    root = _canonical_directory(root)
    folder = root / ".saved"
    if create:
        folder.mkdir(exist_ok=True)
    return _canonical_directory(folder)


def _receipt(root, old_name, *, create=False):
    if not isinstance(old_name, str) or not _AUTO_NAME.fullmatch(old_name):
        raise ValueError("自动归档文件名无效")
    return _receipt_directory(root, create=create) / (old_name + ".json")


def _write_receipt(root, identity, destination, source_stamp, target_stamp):
    key, old_name, _, _ = identity
    path = _receipt(root, old_name, create=True)
    with staging(path) as temp:
        temp.write_text(
            json.dumps(
                dict(
                    id=key,
                    name=old_name,
                    destination=str(destination),
                    sourceStamp=source_stamp,
                    targetStamp=target_stamp,
                ),
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        publish(temp, path)
    return path, _stamp(path)


def saved_path(root, old_name, *, source_identity=None, unchanged=False):
    """Resolve the original history identity after a successful archive move.

    The receipt is not a license to open arbitrary files: the target must still
    be a VLT containing the same acquisition identity. While the old source is
    present (including an interrupted relocation), prefer that source instead.
    """
    root = Path(root).absolute()
    try:
        receipt = _receipt(root, old_name)
        if os.path.lexists(root / old_name) or _linked(receipt):
            return None
        data = json.loads(receipt.read_text(encoding="utf-8"))
        if (
            set(data) != {"id", "name", "destination", "sourceStamp", "targetStamp"}
            or data["name"] != old_name
            or any(
                not isinstance(data[k], list)
                or len(data[k]) != 5
                or any(type(v) is not int for v in data[k])
                for k in ("sourceStamp", "targetStamp")
            )
        ):
            return None
        # A previously opened row can follow a move only if the receipt proves
        # it is the exact source identity it opened before the move.
        if source_identity is not None and (
            tuple(data["sourceStamp"][:4]) != source_identity[:4] or source_identity[4]
        ):
            return None
        path = Path(data["destination"])
        if (
            not path.is_absolute()
            or path.suffix.lower() != ".vlt"
            or path.resolve(strict=True) != path
            or _linked(path)
            or _sidecars(path)
            or ((unchanged or source_identity is not None) and _stamp(path) != tuple(data["targetStamp"]))
        ):
            return None
        identity = _record_identity(path)
        if (
            identity
            and identity[:2] == (data["id"], old_name)
            and identity[2] in ("capture", "instrument")
        ):
            return path
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.DatabaseError):
        pass
    return None


def saved_locations(root):
    """Yield retained history names and their verified moved files."""
    try:
        folder = _receipt_directory(root)
    except (OSError, ValueError):
        return
    for receipt in sorted(folder.glob("*.vlt.json")):
        name = receipt.name.removesuffix(".json")
        path = saved_path(root, name)
        if path is not None:
            yield name, path


def _remove_receipt(path, stamp):
    # Remove only the receipt that this operation created, not a replacement.
    if _stamp(path) == stamp:
        path.unlink()


def _retire(path, destination, root, original, target_stamp):
    stamp, digest, identity, _ = original
    receipt = None
    quarantine = None
    folder = None
    reason = ""
    try:
        if not _check_unchanged(path, stamp) or not _check_unchanged(destination, target_stamp):
            raise ValueError("记录在另存过程中发生变化")
        receipt = _write_receipt(root, identity, destination, stamp, target_stamp)
        if not _check_unchanged(path, stamp) or not _check_unchanged(destination, target_stamp):
            raise ValueError("记录在另存过程中发生变化")
        folder = Path(mkdtemp(dir=root, prefix=".voltlab-retire-"))
        quarantine = folder / path.name
        path.rename(quarantine)
        # A same-filesystem rename can update ctime, so validate inode,
        # length, mtime and the complete bytes before deleting the old name.
        if (
            _stamp(quarantine)[:4] != stamp[:4]
            or _digest(quarantine) != digest
            or _sidecars(path)
            or not _check_unchanged(destination, target_stamp)
            or _stamp(receipt[0]) != receipt[1]
        ):
            raise ValueError("退休旧归档前的记录校验不符")
        quarantine.unlink()
        return True, "", None
    except (OSError, ValueError) as exc:
        reason = str(exc) or type(exc).__name__
        if quarantine is not None and quarantine.exists():
            try:
                _restore_quarantine(quarantine, path)
            except OSError as recovery:
                reason += "；源文件已保留在隔离目录：" + str(recovery)
        retained = (
            quarantine
            if quarantine is not None and os.path.lexists(quarantine)
            else path
            if os.path.lexists(path)
            else None
        )
        if receipt is not None:
            # If the source could not be restored to its old name but remains
            # quarantined, keep the verified location available in history.
            try:
                if os.path.lexists(path) or not _check_unchanged(destination, target_stamp):
                    _remove_receipt(*receipt)
            except (OSError, ValueError):
                pass
        if retained is None:
            reason += "；源路径已被其他操作改变，已另存的目标文件保留"
        return False, reason, None if retained is None else str(retained)
    finally:
        if folder is not None:
            try:
                folder.rmdir()  # Never remove an un-restored record.
            except OSError:
                pass


def save_as(path, destination, root):
    """Publish a verified VLT and retire only its explicitly owned old archive.

    A cancellation returns ``None``. For an imported/legacy/active record, or
    a failed retirement after valid publication, ``moved`` is false; the
    original is retained. ``retained`` identifies the safe copy if retirement
    had to be rolled back. Errors before valid publication leave the original.
    """
    if destination is None:
        return None
    from voltlab.workflow import sessions

    path = Path(path).absolute()
    root = Path(root).absolute()
    destination = Path(destination).absolute()
    # Check the chosen name as entered before canonicalizing its parent.
    if os.path.lexists(destination) or _sidecars(destination):
        raise FileExistsError(destination)
    destination = destination.parent.resolve(strict=True) / destination.name
    if os.path.lexists(destination) or _sidecars(destination):
        raise FileExistsError(destination)
    original = _eligible(path, root)
    info = sessions.copy_record(path, destination)
    target_stamp = _stamp(destination)
    # copy_record verifies a staged file before publishing. Reopen the actual
    # selected path too, and confirm no sidecar is needed before retiring.
    sessions.load(destination, single_input=True)
    sessions.timeline(destination)
    if not _check_unchanged(destination, target_stamp):
        raise ValueError("目标记录在另存回读期间发生变化，原记录已保留")
    result = dict(
        info, path=str(destination), moved=False, retained=str(path) if os.path.lexists(path) else None
    )
    if original is None:
        reason = "非独占自动归档或记录尚未结束，只生成副本，未移动源文件"
        if result["retained"] is None:
            reason += "；源路径已被其他操作改变"
        return dict(result, reason=reason)
    if _record_identity(destination) != original[2] or _logical_digest(destination) != original[3]:
        raise ValueError("目标文件的归档标识或数据不一致，原记录已保留")
    if not _check_unchanged(destination, target_stamp):
        raise ValueError("目标记录在另存回读期间发生变化，原记录已保留")
    moved, reason, retained = _retire(path, destination, root, original, target_stamp)
    return dict(result, moved=moved, retained=retained, reason=reason, archiveId=original[2][0])
