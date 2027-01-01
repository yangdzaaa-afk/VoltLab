"""One copy of each original USB frame, shared by synchronous traces.

Insert frames and their numeric rows on the same SQLite connection and in
the same transaction. A bookmark exposes only the recorded prefix.
"""

import hashlib
import sqlite3
import struct

from .window_frames import MAX_STORED, Buffer, Frames

FIELD = "原始采样窗 / B"
MAX_WIDTH = 131072
MAX_BYTES = 128 * 1024 * 1024


def width(info):
    if not isinstance(info, dict) or FIELD not in info:
        return None
    value = info[FIELD]
    if isinstance(value, list):
        if (
            not 1 <= len(value) <= 10000
            or any(type(v) is not int or not 1 <= v <= MAX_WIDTH for v in value)
            or sum(value) > MAX_BYTES
        ):
            raise ValueError("原始采样窗长度表异常")
        return tuple(value)
    if type(value) is not int or not 1 <= value <= MAX_WIDTH:
        raise ValueError("原始采样窗长度异常")
    return value


def _width_at(size, index):
    if type(size) is int:
        return size
    if not 0 <= index < len(size):
        raise ValueError("原始采样窗长度表缺少对应点号")
    return size[index]


def check(size, frames, count, *, start=0):
    if size is None:
        if frames is not None:
            raise ValueError("未登记的原始采样窗")
    elif isinstance(frames, Frames):
        # The sealed buffer has checked every byte count at append time.
        if (
            type(size) is not int
            or size != frames.width
            or len(frames) != count
            or start + count > MAX_STORED
        ):
            raise ValueError("定时原始采样窗与数据点不匹配")
    elif (
        not isinstance(frames, tuple)
        or len(frames) != count
        or (type(size) is int and size * count > MAX_BYTES)
        or any(
            type(buf) is not bytes or len(buf) != _width_at(size, i)
            for i, buf in enumerate(frames, start)
        )
    ):
        raise ValueError("原始采样窗与数据点不匹配")


def add(db, series, at, frames):
    db.execute("create table if not exists wave_data(hash blob primary key, raw blob not null)")
    db.execute(
        "create table if not exists wave_index(series integer,pos integer,hash blob not null,primary key(series,pos))"
    )
    for i, raw in enumerate(frames, at):
        key = hashlib.sha256(raw).digest()
        db.execute("insert or ignore into wave_data values(?,?)", (key, raw))
        db.execute("insert into wave_index values(?,?,?)", (series, i, key))


def read(db, series, count, size, *, shared=None):
    if shared is not None:
        if count > MAX_STORED:
            raise ValueError("IMPT 记录超过原厂存点范围")
        out = Buffer(size)
    else:
        if type(size) is int and size * count > MAX_BYTES:
            raise ValueError("原始采样窗超过记录上限")
        out = []
    try:
        if shared is not None and (cached := shared.get((size, count))):
            first, view = cached
            # A synchronized channel may share already verified bytes only
            # after every ordering key and digest has also been matched.
            total, matched, unique = db.execute(
                "select count(*),count(b.pos),count(distinct a.pos) from wave_index a left join wave_index b "
                "on b.series=? and b.pos=a.pos and b.hash=a.hash where a.series=?",
                (first, series),
            ).fetchone()
            if total == matched == unique == count:
                return view
        rows = db.execute(
            "select pos,w.hash,case when length(d.raw)<=? then d.raw end "
            "from wave_index w left join wave_data d on w.hash=d.hash "
            "where w.series=? order by pos",
            (size if type(size) is int else max(size), series),
        )
        for i, key, raw in rows:
            if (
                type(i) is not int
                or i != len(out)
                or i >= count
                or type(raw) is not bytes
                or len(raw) != _width_at(size, i)
                or hashlib.sha256(raw).digest() != key
            ):
                raise ValueError(f"第 {series + 1} 条曲线原始采样窗校验失败")
            out.append(raw)
            if shared is not None and len(out) % 64 == 0:
                out.prefix(len(out))
    except sqlite3.Error as exc:
        raise ValueError("找不到完整的原始采样窗") from exc
    if len(out) != count:
        raise ValueError("原始采样窗缺失")
    if shared is not None:
        view = out.prefix(count)
        shared[(size, count)] = series, view
        return view
    return tuple(out)


def include_in_digest(db, digest, channels):
    if not db.execute("select 1 from sqlite_master where type='table' and name='wave_index'").fetchone():
        return
    digest.update(b"VLT-waveforms-v1")
    for i, at, key in db.execute("select series,pos,hash from wave_index order by series,pos"):
        if (
            type(i) is not int
            or not 0 <= i < channels
            or type(at) is not int
            or at < 0
            or type(key) is not bytes
            or len(key) != 32
        ):
            raise ValueError("项目原始采样窗索引异常")
        digest.update(struct.pack("<QQ", i, at))
        digest.update(key)
    for key, raw in db.execute("select hash,raw from wave_data order by hash"):
        if type(raw) is not bytes or len(raw) > MAX_WIDTH or hashlib.sha256(raw).digest() != key:
            raise ValueError("项目原始采样窗内容损坏")
        digest.update(key)
