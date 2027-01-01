"""Append-only raw windows for long IMPT records.

The writer seals a prefix after the acquisition thread publishes its count.
Views can outlive the active session, the SQLite connection and a file move.
Small sequences stay in RAM. Temporary storage is private and auto-closing.
"""

from collections import deque
from collections.abc import Sequence
from tempfile import SpooledTemporaryFile
from threading import Lock
from weakref import finalize

# Native time starts at one interval. It is compared in whole seconds;
# retain the last crossing even when the requested duration is fractional.
MAX_STORED = 500_001
WINDOW_BYTES = (50, 6152, 12296)
CACHE = 2 * 1024 * 1024


class Buffer:
    def __init__(self, width):
        if type(width) is not int or width not in WINDOW_BYTES:
            raise ValueError("未知的 IMPT 采样窗宽度")
        self.width = width
        self._file = SpooledTemporaryFile(max_size=CACHE)
        finalize(self, self._file.close)
        self._lock = Lock()
        self._pending = deque()
        self._written = 0
        self._size = 0

    def __len__(self):
        return self._size

    def __iter__(self):
        return iter(self.prefix(len(self)))

    def append(self, raw):
        # No disk access or viewer lock on the instrument thread.
        if type(raw) is not bytes or len(raw) != self.width or self._size >= MAX_STORED:
            raise ValueError("IMPT 存点数或采样窗长度异常")
        self._pending.append(raw)
        self._size += 1

    def prefix(self, count):
        if not 0 <= count <= self._size:
            raise ValueError("IMPT 已提交的窗口数量无效")
        with self._lock:
            if count > self._written:
                self._file.seek(self._written * self.width)
                while self._written < count:
                    if self._file.write(self._pending[0]) != self.width:
                        raise OSError("无法写入完整的 IMPT 采样窗")
                    self._pending.popleft()
                    self._written += 1
        return Frames(self, range(count))

    def read(self, index, n):
        if index < 0 or index + n > self._written:
            raise ValueError("IMPT 采样窗尚未写入")
        with self._lock:
            self._file.seek(index * self.width)
            data = self._file.read(n * self.width)
        if len(data) != n * self.width:
            raise OSError("IMPT 采样窗数据缺失")
        return data


class Frames(Sequence):
    def __init__(self, buffer, indices):
        self._buffer = buffer
        self._indices = indices

    def __len__(self):
        return len(self._indices)

    @property
    def width(self):
        return self._buffer.width

    def __getitem__(self, at):
        ix = self._indices[at]
        if isinstance(ix, range):
            return Frames(self._buffer, ix)
        return self._buffer.read(ix, 1)

    def __iter__(self):
        indices = self._indices
        if indices.step != 1:
            for i in indices:
                yield self._buffer.read(i, 1)
            return
        page = max(1, CACHE // self.width)
        for i in range(indices.start, indices.stop, page):
            block = self._buffer.read(i, min(page, indices.stop - i))
            for j in range(0, len(block), self.width):
                yield block[j : j + self.width]

    def __deepcopy__(self, memo):
        return self

    def __eq__(self, other):
        if not isinstance(other, (tuple, Frames)) or len(other) != len(self):
            return False
        if isinstance(other, Frames) and self._buffer is other._buffer:
            return self._indices == other._indices
        return all(a == b for a, b in zip(self, other, strict=True))
