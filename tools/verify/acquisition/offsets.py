"""Replay only the zero-offset checks in CHI 21.02, using simulated bytes.

Both implementations send to memory. Native calibration data are supplied
separately; the gain and sweep sections of the hardware test never run.
"""

import argparse
import struct
from collections import deque
from pathlib import Path
from random import Random
from unittest.mock import patch

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EFLAGS, UC_X86_REG_ESP

from voltlab.acquisition.checks import offsets
from voltlab.acquisition.chi660 import Link
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.link660 import firmware_fields

from .ocpt import ECHO, FRAME
from .replies import Replies
from .transport import HANDSHAKE, OBJ, NativeTransport

VERSION = bytes(16) + struct.pack(">H", 2202) + bytes([2, 2, 1, 0, 1, 1, 0, 0])


class OffsetHost(NativeTransport):
    def __init__(self, exe):
        super().__init__(exe)
        for lo, hi in (
            (0x82FCD0, 0x82FE62),
            (0x832770, 0x832D64),
            (0x833B2F, 0x833B8C),
            (0x834E90, 0x835648),
            (0x8363D0, 0x836450),
            (0x836800, 0x83688D),
            (0x8372E0, 0x837D5D),
            (0x4316D0, 0x431770),
            (0x431800, 0x431861),
            (0xBF9000, 0xC90000),
            (0xD915E8, 0xD91624),
            (0x7D598B, 0x7D59F1),
            (0x7D5A2E, 0x7D5ACE),
            (0x41D500, 0x41D53F),
            (0xBA378F, 0xBA3849),
            (0xBB4A2E, 0xBB4A57),
        ):
            self.load(lo, hi)
        for addr in (0x8374A0, 0x837BDC, HANDSHAKE):
            self.em.hook_add(UC_HOOK_CODE, self.hook, begin=addr, end=addr)
        # ADC coefficients are already provided in the verified in-memory layout.
        self.stub(0x831990, 0)

    def hook(self, em, addr, *_):
        if addr == 0x8374A0:
            self.slot = self.get(em.reg_read(UC_X86_REG_ESP) + 4)
            self.start = len(self.tx)
        elif addr == 0x837BDC:
            buf = bytes(self.tx[self.start :])
            assert buf.startswith(ECHO) and int.from_bytes(buf[2:4], "little") == self.slot
            answer = {63: b"\x00", 62: VERSION}.get(self.slot, b"")
            if self.slot == 7:
                answer = self.data.popleft()
            self.rx += answer
            self.frames.append((buf, answer))
            self.waits.append(0)
        elif addr == HANDSHAKE:
            assert self.cursor == len(self.rx)
            self.rx += ECHO

    def _windows(self, em, addr, *args):
        if self.api[addr] == b"Sleep":
            self.waits[-1] += self.get(em.reg_read(UC_X86_REG_ESP) + 4)
        return super()._windows(em, addr, *args)

    def prepare(self, numbers, coeff):
        self.reset()
        self.put(FRAME - 0x808, OBJ)
        self.put(OBJ + 0x9C, 660)
        self.put(OBJ + 0x370, 0)
        self.put(OBJ + 0x14C, 0)
        self.em.mem_write(0xE177A4, struct.pack("<f", coeff["zero"]))
        self.em.mem_write(0xD91614, struct.pack("<f", coeff["gain"]))
        self.data = deque(n.to_bytes(4, "little") for n in numbers)
        self.frames = []
        self.waits = []

    def replay(self, numbers, coeff):
        self.prepare(numbers, coeff)
        self.run(0x83277A, end=0x832817)
        self.run(0x83282A, end=0x832D64)
        self.run(0x833B2F, end=0x833B8C)
        assert not self.data and self.cursor == len(self.rx)
        return [
            *struct.unpack("<6f", self.em.mem_read(FRAME - 0x78, 24)),
            struct.unpack("<f", self.em.mem_read(FRAME - 0x7FC, 4))[0],
        ]

    def passes(self, value, index):
        self.put(FRAME - 0x5C, OBJ)
        if index == 7:
            self.em.mem_write(OBJ + 0xBC, struct.pack("<f", value))
            self.run(0x7D598B, end=0x7D59AB)
            # JNE to "Potential offset test OK."
            return not (self.em.reg_read(UC_X86_REG_EFLAGS) & 64)
        self.em.mem_write(OBJ + 0x158 + index * 4, struct.pack("<f", value))
        self.put(FRAME - 0x14, index)
        self.run(0x7D5A4A, end=0x7D5A76)
        # JP skips the failure path for this range.
        return bool(self.em.reg_read(UC_X86_REG_EFLAGS) & 4)

    def compare(self, numbers, coeff):
        values = self.replay(numbers, coeff)
        flags = [self.passes(v, i + 1) for i, v in enumerate(values)]
        peer = Replies(self.frames)
        trace = dict(firmware=firmware_fields(VERSION))
        waits = [0] * len(self.frames)

        def delay(seconds):
            waits[len(peer.sent) // 3 - 1] += round(1000 * seconds)

        with patch("voltlab.acquisition.chi660.sleep", delay):
            result = offsets.execute(Link(peer, trace), coeff)
        assert not peer.steps and not peer.rx and trace["exit_sequence"] == "sent"
        assert waits == self.waits
        assert values == [entry["offset_V"] for entry in result["readings"]]
        assert flags == [entry["passed"] for entry in result["readings"]]
        return result


def verify(exe):
    h = OffsetHost(exe)
    rng = Random(66022)
    n = points = 0
    for zero, gain in [(0, 1), (0.00767, 0.9934), (-0.0132, 1.016), (0.117, 1.04)]:
        coeff = dict(channel=1, span=10.0, zero=single(zero), gain=single(gain))

        def raw(v):
            return round((32768 + 32768 * (coeff["zero"] + v * coeff["gain"]) / 10) * 50000)

        for t in range(32):
            values = [rng.uniform(-0.095, 0.095) for _ in range(7)]
            if t < 12:
                values = [(-1) ** (t + i) * (0.01 + (t - 6) * 1e-7) for i in range(7)]
            numbers = [raw(v) for v in values]
            if t == 12:
                numbers[-1] = 65535 * 50000
            elif t == 13:
                numbers[-1] = 0
            elif t == 14:
                numbers = [raw(0)] * 7
            result = h.compare(numbers, coeff)
            assert result["passed"] == all(r["passed"] for r in result["readings"])
            n += 1
            points += len(numbers)
    return n, points, len(h.frames)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对工具依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    print(
        "零偏检查对照 %d 组，共 %d 个读数，每组 %d 次请求。未连接仪器。" % verify(parser.parse_args().exe)
    )
