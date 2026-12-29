"""Receive verified VLRX/1 frames incrementally. This offline file format is not a device protocol."""

import hashlib
from itertools import chain

from voltlab.acquisition import framing
from voltlab.acquisition.current_stream import CurrentReceiver
from voltlab.acquisition.decoders.adc import Receiver
from voltlab.acquisition.examples import demo, impedance_demo, pulse_demo
from voltlab.acquisition.framing import header, pack
from voltlab.acquisition.samples import Samples

__all__ = ("Capture", "bundle", "demo", "header", "impedance_demo", "pack", "pulse_demo", "read")


class Capture:
    """One descriptor, one coordinate generator and one receiver across all input blocks."""

    def __init__(self, stream, title, *, design=None, note=""):
        self.title = title
        self.design = design
        self.note = note
        self.spec, self.axis, self.origin = framing.descriptor(stream)
        if design is not None and self.origin != "synthetic":
            raise ValueError("试读方案仅用于合成输入")
        self.program = None
        if type(self.axis) is dict and "stages" in self.axis:
            from .potential_stream import resolve

            self.program = resolve(self.spec, self.axis, self.origin)
            axis = self.program.times()
        else:
            axis = framing.coordinates(self.spec, self.axis)
        # Validate lazy sweep settings now, before creating a recording.
        self.coordinates = chain((next(axis),), axis)
        self.receiver = (
            CurrentReceiver(self.spec, self.axis)
            if self.axis and self.spec.method in ("CPCR", "ISTEP")
            else Receiver(self.spec)
        )
        self.samples = Samples(self.spec)
        self.digest = hashlib.sha256()
        self.blocks = 0
        self.issue = ""
        self.closed = False
        self.waiting = ""

    @property
    def count(self):
        return self.samples.count

    @property
    def status(self):
        if self.receiver.state == "limit":
            return "电位越限"
        if self.closed:
            return "异常截断" if self.issue else "收齐预期字节"
        return "等待数据" if self.waiting else "正在接收"

    def finish(self, issue=""):
        if self.closed:
            return
        self.closed = True
        status = self.receiver.close()
        self.issue = issue or ("" if status == "payload" else self.receiver.detail)
        self.waiting = ""

    def advance(self, stream, *, follow=False):
        """Read at most one checked block. A growing file may pause mid-header or mid-block.

        Return True after a block, False at a terminal boundary and None while waiting.
        The seekable input must be positioned immediately after the last complete block.
        """
        if self.closed:
            return False
        if follow:
            start = stream.tell()
        self.waiting = ""
        try:
            block = framing.frame(stream, framing.CAP)
        except EOFError as exc:
            if follow and self.receiver.state != "payload":
                stream.seek(start)
                self.waiting = str(exc)
                return None
            self.finish(str(exc))
            return False
        except ValueError as exc:
            self.finish(str(exc))
            return False
        if block is None:
            if follow and self.receiver.state != "payload":
                self.waiting = "等待下一块数据"
                return None
            self.finish()
            return False
        self.blocks += 1
        if self.blocks > framing.MAX_BLOCKS:
            raise ValueError("接收测试块过多")
        if self.receiver.state == "payload":
            self.finish("预期点数之后还有记录块")
            return False

        self.digest.update(block)
        self._decode(block)
        return True

    def _decode(self, block):
        rec = self.receiver
        data = memoryview(bytes(rec.pending) + block)
        for start in range(0, len(block), 65536):
            # Bound the number of temporary Point objects for large transfers.
            if start and rec.state == "payload":
                self.finish("预期点数之后还有字节")
                return
            points = rec.feed(block[start : start + 65536])
            if points:
                self.samples.append(points, data, self.coordinates)
                data = data[len(points) * self.spec.size :]
            if rec.state in ("invalid", "excess", "limit"):
                self.finish(rec.detail)
                return

    def traces(self, name_type):
        return self.samples.traces(self, name_type)


def read(stream, title, name_type):
    capture = Capture(stream, title)
    while capture.advance(stream):
        pass
    if capture.count < 2:
        raise ValueError("没有足够的完整可信点。" + capture.issue)
    return capture.traces(name_type)


def bundle(path, name_type):
    if path.stat().st_size > framing.MAX_FILE:
        raise ValueError("接收记录文件过大")
    with path.open("rb") as fp:
        return read(fp, path.name, name_type)
