"""Read one complete BIN version even if a watched folder is being updated."""

import os
import stat
from dataclasses import dataclass

from voltlab.formats.dataio import binary_bundle


@dataclass(frozen=True)
class Stamp:
    device: int
    file_id: int
    modified_ns: int
    size: int

    @classmethod
    def of(cls, info):
        if not stat.S_ISREG(info.st_mode):
            raise OSError("请选择普通文件")
        return cls(info.st_dev, info.st_ino, info.st_mtime_ns, info.st_size)


def stamp(path):
    return Stamp.of(path.stat())


def read_bin(path, expected=None):
    if path.suffix.lower() != ".bin":
        raise ValueError("请选择 BIN 文件")
    before = stamp(path)
    if expected is not None and expected != before:
        raise OSError("文件已更新，请重新选择")
    with path.open("rb") as file:
        raw = file.read()
        after = Stamp.of(os.fstat(file.fileno()))
    if before != after or len(raw) != before.size or before != stamp(path):
        raise OSError("文件仍在写入或已被替换，请等保存完成")
    return binary_bundle(path.name, raw)
