"""Open a read-only VLRX input. A follow session accepts append-only file growth."""

import io
import os
from contextlib import contextmanager
from pathlib import Path

from voltlab.acquisition.framing import MAX_FILE
from voltlab.acquisition.rx_capture import Capture
from voltlab.data import TraceName


class Source:
    """Inspect only the descriptor until the caller starts the incoming signal."""

    def __init__(self, path=None, *, data=None, title=None, design=None, note=""):
        if (path is None) == (data is None):
            raise ValueError("请指定一个离线接收来源")
        self.path = Path(path) if path is not None else None
        self.title = self.path.name if self.path else str(title or "接收演示")
        self.data = data
        self.design = design
        self.note = note
        self.stat = None
        if self.path is not None:
            if self.path.suffix.lower() != ".vlrx" or not self.path.is_file():
                raise ValueError("请选择 VLRX 离线接收文件")
            self.stat = self.path.stat()
            if self.stat.st_size > MAX_FILE:
                raise ValueError("接收记录文件过大")
        with self._open() as fp:
            capture = Capture(fp, self.title, design=self.design, note=self.note)
            size = fp.tell()
            fp.seek(0)
            self.descriptor = fp.read(size)
        self.planned = capture.spec.length
        self.sample_bytes = capture.spec.size
        if self.planned < 2:
            raise ValueError("至少需要两个采样点")
        self.origin = capture.origin
        self.method = capture.spec.method
        self.items = capture.traces(TraceName)

    def _open(self):
        if self.path is not None:
            return self.path.open("rb", buffering=0)
        return io.BytesIO(self.data)

    def verify(self, fp, previous):
        if self.path is None:
            return None
        disk = self.path.stat()
        opened = os.fstat(fp.fileno())
        if not os.path.samestat(disk, self.stat) or not os.path.samestat(opened, self.stat):
            raise ValueError("接收文件已被替换")
        if opened.st_size > MAX_FILE:
            raise ValueError("接收文件超过读取限制")
        if opened.st_size < previous.st_size or opened.st_size < fp.tell():
            raise ValueError("接收文件长度回退，已停止跟随")
        if opened.st_size == previous.st_size and opened.st_mtime_ns != previous.st_mtime_ns:
            raise ValueError("接收文件被原位改写，请重新打开")
        if opened.st_size != previous.st_size:
            end = fp.tell()
            fp.seek(0)
            prefix = fp.read(len(self.descriptor))
            fp.seek(end)
            if prefix != self.descriptor:
                raise ValueError("接收描述发生变化")
        return opened

    @contextmanager
    def open(self):
        with self._open() as fp:
            previous = self.verify(fp, self.stat)
            if fp.read(len(self.descriptor)) != self.descriptor:
                raise ValueError("接收描述发生变化，请重新选择文件")
            fp.seek(0)
            capture = Capture(fp, self.title, design=self.design, note=self.note)
            yield fp, capture, previous
