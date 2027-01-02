"""Disk-backed scratch views. Only committed VLT chunks are recovery evidence."""

import mmap
from tempfile import TemporaryFile

import numpy as np

BLOCK_BYTES = 4 * 1024 * 1024


class Growth:
    """Grow the mapped extent, keeping published prefix views alive across remaps."""

    def __init__(self):
        self.file = None

    def close(self):
        if self.file is not None:
            self.file.close()

    def extend(self, rows, limit):
        n, cols = rows.shape
        stride = 8 * cols
        block = max(1, BLOCK_BYTES // stride)
        if 2 * n <= block:
            new = np.empty((min(2 * n, limit), cols))
            new[:n] = rows
            return new
        if self.file is None:
            self.file = TemporaryFile(buffering=0)
            if self.file.write(rows) != rows.nbytes:
                raise OSError("长记录缓存写入不完整")
        end = min(n + block, limit)
        # Extend by writing, not truncate: Windows permits concurrent mapped readers.
        self.file.seek(end * stride - 1)
        if self.file.write(b"\0") != 1:
            raise OSError("长记录缓存空间不足")
        return np.ndarray((end, cols), dtype=np.float64, buffer=mmap.mmap(self.file.fileno(), 0))


def equal(a, b):
    return len(a) == len(b) and all(
        np.array_equal(a[i : i + 32768], b[i : i + 32768]) for i in range(0, len(a), 32768)
    )
