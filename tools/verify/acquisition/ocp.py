"""Replay the separate CHI660E 21.02 Open Circuit Potential menu operation.

No device or Windows API access. Synthetic replies are fed to the native
host byte readers. This is separate from the OCPT time series.
"""

import argparse
import struct
from pathlib import Path
from random import Random
from unittest.mock import patch

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_ESP

from tools.verify.acquisition.calibration import Scale
from tools.verify.acquisition.replies import Replies
from tools.verify.acquisition.transport import HANDSHAKE, OBJ, RETURN, SEND, STACK, TRAP
from voltlab.acquisition import chi660, spot

ECHO = b"\x55\xaa"


class Spot(Scale):
    def __init__(self, exe):
        super().__init__(exe)

        # Match the original English menu item, MFC handler and its direct call.
        def at(va, size):
            return self.pe.get_data(va - self.pe.OPTIONAL_HEADER.ImageBase, size)

        assert at(0x125A954, 46).decode("utf-16le") == "&Open Circuit Potential"
        assert struct.unpack("<H", at(0x125A952, 2)) == (0x8020,)
        assert struct.unpack("<6I", at(0xC2A328, 24)) == (0x111, 0, 0x8020, 0x8020, 0x39, 0x4F9F30)
        assert at(0x4F9FDB, 5) == struct.pack("<Bi", 0xE8, 0x70CF00 - 0x4F9FE0)
        self.map_pages(0, 4096)  # simulated fs:[0] for the local calibration object
        self.map_pages(0xE12000, 0xE13000)
        for start, end in (
            (0x6FFD09, 0x6FFD18),
            (0x6FFE4F, 0x6FFE82),
            (0x709270, 0x709298),
            (0x709D30, 0x709D4C),
            (0x70CE40, 0x70D0E5),
            (0x70D250, 0x70D288),
            (0x70D630, 0x70D687),
            (0x70D6E0, 0x70D7AD),
            (0x70DB90, 0x70DBDB),
            (0x7C9FA0, 0x7CA095),
            (0x431800, 0x431861),
            (0x82D970, 0x82DAEA),
            (0x837300, 0x83731C),
            (0x831990, 0x8319B4),
            (0xBF9890, 0xBF9894),
            (0xBFDFF0, 0xBFDFF4),
            (0xBFEEF4, 0xBFEEF8),
            (0xBFF144, 0xBFF148),
            (0xC003C4, 0xC003C8),
            (0xC01DB8, 0xC01DBC),
            (0xC08398, 0xC083A0),
            (0xC392F0, 0xC392F8),
            (0xC89060, 0xC89068),
            (0xD915E8, 0xD915EC),
        ):
            self.load(start, end)
        self.stub(0x82C720, 1, self.constructor)
        self.stub(0x81AB80, 0)
        self.stub(0xBA2C99, 0)
        self.stub(TRAP + 0x200, 1)  # cursor only
        self.put(0xBF8748, TRAP + 0x200)
        for addr in (SEND, 0x8374A0, HANDSHAKE, 0x709D30, 0x837300):
            self.em.hook_add(UC_HOOK_CODE, self.observe, begin=addr, end=addr)

    def constructor(self, em, *_):
        obj = em.reg_read(UC_X86_REG_ECX)
        em.mem_write(obj, bytes(0x58C))
        em.mem_write(obj + 0x3E8, self.constants)

    def observe(self, em, addr, *_):
        arg = self.get(em.reg_read(UC_X86_REG_ESP) + 4)
        if addr == HANDSHAKE:
            assert self.cursor == len(self.rx)
            self.rx += ECHO + self.pending.pop(0)
        elif addr in (SEND, 0x8374A0):
            self.frames.append((arg, len(self.tx), self.ticks))
        else:
            value = struct.unpack("<f", struct.pack("<I", arg))[0]
            self.waits.append((len(self.frames), value))

    def capture(self, adc, status, measurement, ref=1 << 31, *, sweep=None):
        self.reset()
        self.frames = []
        self.waits = []
        self.pending = [
            b"",
            ref.to_bytes(4, "little"),
            adc[:4],
            adc,
            b"",
            b"",
            bytes([status]),
            b"",
            b"",
            b"",
            b"",
            measurement.to_bytes(4, "little"),
            b"",
            b"",
            b"",
        ]
        self.responses = list(self.pending)
        bp = STACK - 0x2000
        self.put(bp - 0x14, OBJ)
        self.run(0x82D0FE, end=0x82D12B)
        self.constants = bytes(self.em.mem_read(OBJ + 0x3E8, 12))
        self.put(bp - 0x18, OBJ)
        self.run(0x6FFD09, end=0x6FFD18)
        self.run(0x6FFE4F, end=0x6FFE82)
        self.put(OBJ + 0x12F4, 660)
        if sweep is None:
            self.run(0x70CF00, end=RETURN + 6)
        else:
            # Parameter 646/1114 -> 0x6CB720 +28 -> 0x4E49FF +8006BC
            # -> 0x4E6A18 +FC8 on the actual run object at EBP-325C.
            self.load(0x705B5C, 0x705C86)
            self.load(0xC09340, 0xC09348)
            self.put(bp - 0x27C, OBJ)
            self.put(OBJ + 0x12F0, 1)
            self.put(OBJ + 0xFC8, 1)
            a, b = sweep
            self.em.mem_write(OBJ + 0x15CC, struct.pack("<f", a))
            self.em.mem_write(OBJ + 0x15D8, struct.pack("<3f", b, max(a, b), min(a, b)))
            self.run(0x705B5C, end=0x705C86)
        assert not self.pending and self.cursor == len(self.rx)
        self.records = [
            bytes(self.tx[k:j])
            for (_, k, _), j in zip(self.frames, [r[1] for r in self.frames[1:]] + [len(self.tx)])
        ]
        return self.floats(RETURN + 16 if sweep is None else OBJ + 0x15E4, 1)[0]


def verify(exe, n=256):
    native = Spot(exe)
    rng = Random(660)
    for i in range(n):
        offsets = [rng.uniform(-0.02, 0.02) for _ in range(4)]
        gains = [rng.uniform(0.97, 1.03) for _ in range(4)]
        inputs = offsets + [
            z + t * g * (-1 if i % 2 else 1) for z, t, g in zip(offsets, (9, 2.4, 9, 2.4), gains)
        ]
        adc = struct.pack(
            "<18I",
            *[round(32768 * 50000 * (1 + v / s)) for v, s in zip(inputs, [10, 2.5] * 4)],
            *([32768 * 50000] * 10),
        )
        raw = rng.randrange(65535 * 50000 + 1)
        profile = i % 4
        ref = round(rng.uniform(0.986, 1.014) * (1 << 31))
        expected = native.capture(adc, profile, raw, ref)
        assert native.get(OBJ + 0x19A4) == 1
        assert native.waits == [
            (1, 5),
            (1, 10),
            (1, 50),
            (5, 2),
            (5, 10),
            (8, 3),
            (9, 3),
            (10, 3),
            (10, 100),
            (13, 3),
            (14, 3),
            (15, 1),
        ]
        assert native.delays == [100]
        peer = Replies(zip(native.records, native.responses, strict=True))
        delays = []
        with patch.object(chi660, "sleep", delays.append):
            trace = {}
            actual = spot.measure(chi660.Link(peer, trace))
        assert not peer.steps and not peer.in_waiting
        assert trace["exit_sequence"] == "sent"
        assert all(step["complete"] for step in trace["steps"])
        assert delays == [0.085, 0.012, 0.1, 0.003, 0.003, 0.103, 0.003, 0.003, 0.01]
        assert native.floats(0xD915E8, 1)[0] == actual["ratio"]
        assert expected == actual["potential_V"], (expected, actual, i)
    return n


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description="离线逐条核对原厂单次测电位操作与数值")
    parser.add_argument("exe", type=Path)
    print(f"单次电位读取核对 {verify(parser.parse_args().exe)} 组。无设备连接。")
