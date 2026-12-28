"""Reference host flow from the method settings to the final serial request.

Emulates CHI660E 21.02 computation fragments with synthetic device bytes.
Skips the Windows GUI and file writing; no device or process is opened.
"""

import argparse
import struct
from pathlib import Path

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_ESP

from tools.verify.acquisition.ocpt import ECHO, FRAME, Cycle, X, Y
from tools.verify.acquisition.transport import OBJ, TRAP
from voltlab.acquisition import ocpt_run
from voltlab.acquisition.decoders.adc import Channel, single
from voltlab.acquisition.requests import inspect_request


class Host(Cycle):
    def __init__(self, exe):
        super().__init__(exe)
        for lo, hi in (
            (0xBF9000, 0xC90000),
            (0xD915E8, 0xD91690),
            (0x6FF16F, 0x700942),
            (0x54C670, 0x54E7C2),
            (0x438200, 0x43823F),
            (0x702570, 0x708E20),
            (0x709270, 0x7097B0),
            (0x70B270, 0x70C6EC),
            (0x70D0F0, 0x70DCF0),
            (0x70DF30, 0x70E110),
            (0x7CA0E0, 0x7CA290),
            (0x758D10, 0x758EBE),
            (0x759549, 0x759555),
            (0x41D500, 0x41D53F),
            (0xBA378F, 0xBA3849),
            (0x45C300, 0x45C33F),
        ):
            self.load(lo, hi)
        self.map_pages(0xE12000, 0xE13000)
        self.map_pages(0xBA3D70, 0xBA3D80)
        self.em.mem_write(0xBA3D70, bytes.fromhex("d9ecdd442404d9f1c3"))  # log10
        self.stub(0xBB4A2E, 0)
        for addr in (0x48E270, 0x48F4D0, 0x48DA50, 0x48E110, 0x48DEE0, 0x490CD0, 0x48DFF0):
            self.stub(addr, 1)
        self.stub(0x492080, 0)
        self.ui = TRAP + 0x400
        self.put(self.ui, self.ui + 0x10)
        self.put(self.ui + 0x10 + 0x5C, self.ui + 0x100)
        self.stub(self.ui + 0x100, 4)
        self.put(self.ui + 0x10 + 0x38, self.ui + 0x110)
        self.put(self.ui + 0x10 + 0x40, self.ui + 0x110)
        self.stub(self.ui + 0x110, 3)
        self.stub(0xBA36B8, 0)
        self.stub(0xBA2DB3, 0, lambda em, *_: em.reg_write(UC_X86_REG_EAX, 0))

        for addr in (0x709D30, 0x709D00, TRAP + 32):
            self.em.hook_add(UC_HOOK_CODE, self.delay, begin=addr, end=addr)

    def delay(self, em, addr, *_):
        val = self.get(em.reg_read(UC_X86_REG_ESP) + 4)
        if addr == 0x709D30:
            val = struct.unpack("<f", struct.pack("<I", val))[0]
        self.waits.append((len(self.frames), int(val)))

    def observe(self, em, addr, *args):
        if addr == 0x7595A7 and self.raw is None:
            width = self.get(OBJ + 0x1B94)
            divider = int(self.f(0x1E3C))
            self.raw = b"".join(
                (int((32800 + (i % 71)) * divider + i)).to_bytes(width, "little")
                for i in range(self.get(OBJ + 0x1B88) + 2)
            )
        super().observe(em, addr, *args)

    def f(self, off):
        return struct.unpack("<f", self.em.mem_read(OBJ + off, 4))[0]

    def floats(self, settings):
        for off, val in settings.items():
            self.em.mem_write(OBJ + off, struct.pack("<f", val))

    def init(self, dt=0.1, seconds=1, method=26, *, raw=None, zero=0.007, gain=0.993):
        self.reset()
        self.frames = []
        self.waits = []
        self.records = []
        self.missing = 0
        self.halted = ""
        self.between = None
        self.used = None
        self.exit_at = 0
        self.raw = raw
        self.put(FRAME - 0x18, OBJ)
        self.run(0x6FF16F, end=0x700942)
        self.run(0x54C670, obj=OBJ + 0xC10)
        # Initial state at the method-settings boundary, not an execution of
        # device identification. No pretreatment, accessories, hold or bias.
        self.put(FRAME - 0x27C, OBJ)
        self.put(FRAME + 8, self.ui)
        for off, v in {
            0x1338: 0,
            0xFE8: 0,
            0xFEC: 0,
            0x10: 660,
            0xF10: 1,
            0x12F0: method,
            0x12F4: 660,
            0x1348: 4000,
            0x134C: 60000,
            0x135C: 50,
            0x197C: X,
            0x1980: Y,
        }.items():
            self.put(OBJ + off, v)
        self.floats({0x1604: dt, 0x1620: seconds, 0x15DC: 1, 0x15E0: -1, 0x1890: 0.0001, 0x1610: 0})
        self.put(0xE17CC0, 1)
        self.put(0xE17680, 2202)
        self.em.mem_write(0xE177A4, struct.pack("<4f", zero, 0.003, 0.008, 0.0032))
        self.em.mem_write(0xD91614, struct.pack("<4f", gain, 0.998, 0.994, 0.999))
        self.settings_boundary()
        self.run(0x702570, end=0x708A08, limit=12000000)

    def settings_boundary(self):
        """Set additional method fields before entering the common validation path."""

    def verify_series(self, interval, n):
        self.init(interval, interval * n)
        t = ocpt_run.plan(interval, n)
        settings = [*ocpt_run.setup(interval), (ocpt_run._series(t), 0), *ocpt_run.finish()]
        assert len(self.records) == len(settings) == 39 and self.get(OBJ + 0x1340) == n
        expected_waits = []
        for i, ((tx, echo), (packet, wait)) in enumerate(zip(self.records, settings, strict=True), 1):
            assert echo == ECHO and tx == ECHO + packet, (
                interval,
                n,
                i,
                inspect_request(tx, echo),
                inspect_request(ECHO + packet, ECHO),
            )
            if wait:
                expected_waits.append((i, wait))
            if i == 25:
                expected_waits.extend([(i, 100), (i, 100)])
        assert self.waits == expected_waits
        assert self.tx == b"".join(
            row[0] + (bytes((27, 27)) if i == 25 else b"") for i, row in enumerate(self.records, 1)
        )
        spec = Channel(
            "OCPT",
            t.mode,
            n,
            10.0,
            single(0.007),
            single(0.993),
            9.8,
            t.interval,
            divider=t.low + 65536 * t.high,
        )
        assert self.used == n * spec.size
        for i, (x, y) in enumerate(zip(self.series(X, n), self.series(Y, n), strict=True)):
            decoded = spec.sample(self.raw[i * spec.size : (i + 1) * spec.size], i, 0)
            assert x == single((i + 1) * t.interval)
            assert y == decoded.value, (interval, n, i, y, decoded.value)
        return self.raw[: self.used]

    def series(self, base, n):
        return struct.unpack(f"<{n}f", self.em.mem_read(base, n * 4))


def verify(exe):
    host = Host(exe)
    cases = points = 0
    for interval in ocpt_run.FILTER:
        for n in (2, 3, 4, 5, 7, 10, 16, 20, 33, 50, 64, 100, 150, 300, 1000, 3000):
            if n * interval > 300:
                continue
            host.verify_series(interval, n)
            cases += 1
            points += n
    return cases, points


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description="从原厂实验设置到 OCPT 退出，使用模拟设备")
    parser.add_argument("exe", type=Path)
    print("通信与数值共 %d 组 %d 点，未连接仪器。" % verify(parser.parse_args().exe))
