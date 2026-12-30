"""Read interrupted VLT records without changing the original recording."""

import shutil
import sqlite3
import stat
from contextlib import closing, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from .channels import reader


def _stamp(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("恢复只适用于普通记录文件")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _recovered_copy(path):
    # SQLite's hot rollback journal contains the previous committed pages.
    # Do not delete it or open the user's original in writable mode. Recover
    # a stable copy instead. This is not a recovery path for an active writer
    # (SQLITE_BUSY), a WAL, or a damaged/missing journal.
    path = path.resolve()
    journal = path.with_name(path.name + "-journal")
    inputs = (path, journal)
    before = [_stamp(p) for p in inputs]
    if path.with_name(path.name + "-wal").exists():
        raise ValueError("记录仍有 WAL，无法使用回滚日志恢复")
    with TemporaryDirectory(prefix="voltlab-rollback-") as folder:
        target = Path(folder) / path.name
        targets = (target, target.with_name(target.name + "-journal"))
        for source, dest, stamp in zip(inputs, targets, before, strict=True):
            shutil.copyfile(source, dest)
            if dest.stat().st_size != stamp[2]:
                raise ValueError("记录在恢复复制时发生变化")
        if [_stamp(p) for p in inputs] != before:
            raise ValueError("记录在恢复复制时发生变化")
        with closing(sqlite3.connect(target)) as db:
            db.execute("pragma trusted_schema=OFF")
            # A read on the writable copy triggers SQLite's own rollback.
            # Do not reconstruct pages or fabricate missing samples.
            if db.execute("pragma quick_check(1)").fetchone() != ("ok",):
                raise ValueError("回滚后的记录文件校验失败")
        with closing(reader(target)) as db:
            yield db


@contextmanager
def record_reader(path):
    """Read a committed snapshot, rolling back a hot journal on a copy only."""
    db = reader(path)
    try:
        db.execute("select 1 from run").fetchone()
    except sqlite3.OperationalError as exc:
        db.close()
        if (
            getattr(exc, "sqlite_errorcode", None) != sqlite3.SQLITE_READONLY_ROLLBACK
            or path.suffix.lower() != ".vlt"
        ):
            raise
        with _recovered_copy(path) as recovered:
            yield recovered
        return
    except BaseException:
        db.close()
        raise
    with closing(db):
        yield db
