"""Isolate the information-dialog and acquisition initialization readers.

No executable is launched. Windows I/O uses scripted byte queues. No model
selection, device authentication or firmware writes are implemented.
"""

import argparse
from datetime import date
from pathlib import Path
from random import Random

from tools.verify.acquisition.transport import OBJ, STACK, NativeTransport
from voltlab.acquisition.link660 import VERSION_QUERY, firmware_fields


class Info(NativeTransport):
    def __init__(self, exe):
        super().__init__(exe)
        for start, end in (
            (0x82ECA0, 0x82EE80),
            (0x8374A0, 0x837D5D),
            (0x4316D0, 0x431769),
            (0x7023FF, 0x702525),
        ):
            self.load(start, end)
        self.stub(0x407CB0, 1)

    def readback(self, data, *, dialog):
        self.reset(b"\x55\xaa" + data)
        bp = STACK - 0x2000
        if dialog:
            self.put(bp - 0x4C8, OBJ)
            self.put(OBJ + 0x9C, 660)
            self.run(0x82ECA0, end=0x82EE80)
            result = tuple(self.get(bp - offset) for offset in (0x48C, 4, 0xC, 0x494, 0x490))
        else:
            self.put(bp - 0x27C, OBJ)
            self.run(0x7023FF, end=0x702525)
            result = self.get(0xE17680)
        return bytes(self.tx), self.cursor, result


def verify(exe):
    native = Info(exe)
    rng = Random(660)
    for _ in range(128):
        version = rng.randint(100, 9999)
        revised = date(rng.randint(2000, 2099), rng.randint(1, 12), rng.randint(1, 28))
        digits = bytes(map(int, revised.strftime("%y%m%d")))
        payload = rng.randbytes(15) + bytes([1]) + version.to_bytes(2, "big") + digits + rng.randbytes(2)
        fields = firmware_fields(payload)
        major, minor = divmod(version, 100)
        assert fields == dict(version=f"{major:02d}.{minor:02d}", revision=revised.isoformat())
        for dialog in (False, True):
            for count in (24, 25, 26):
                tx, used, result = native.readback(payload[:count], dialog=dialog)
                assert tx == b"\x55\xaa" + VERSION_QUERY and used == 2 + count
                expected = (major, minor, revised.year, revised.month, revised.day) if dialog else version
                assert result == expected
    return 128 * 2 * 3


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description="对照两条原厂版本读取路径，不连接设备")
    parser.add_argument("exe", type=Path)
    print(f"通过 {verify(parser.parse_args().exe)} 组独立路径对照。没有访问串口。")
