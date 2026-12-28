"""Exercise two fixed calibration reads and compare the first eight numeric values.
Only synthetic input is used by the CLI. No serial port access or adjustment.
"""

import argparse
import struct
from pathlib import Path
from random import Random

from tools.verify.acquisition.firmware import Info
from tools.verify.acquisition.transport import OBJ, STACK
from voltlab.acquisition.calibration import adc_fields
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.link660 import ADC_PREFIX_QUERY, ADC_RECORD_QUERY


class Scale(Info):
    def __init__(self, exe):
        super().__init__(exe)
        self.map_pages(0xD91000, 0xD92000)
        for start, end in (
            (0x709300, 0x7094A3),
            (0xBF9654, 0xBF9658),
            (0xC2BAE4, 0xC2BAE8),
            (0xC72928, 0xC72930),
            (0x8319B4, 0x831A1F),
            (0x831A6A, 0x832296),
            (0x832390, 0x832439),
            (0x41D500, 0x41D53F),
            (0xBA378F, 0xBA3849),
            (0x82D0FE, 0x82D12B),
            (0xC72DD0, 0xC72DD4),
            (0xC88C0C, 0xC88C14),
            (0xC04DE8, 0xC04DF0),
            (0xC083A0, 0xC083B8),
            (0xC14B68, 0xC14BF8),
            (0xC72EC0, 0xC72EC8),
            (0xC89068, 0xC89090),
        ):
            self.load(start, end)
        # CRT floating-point control. The finite-input absolute value runs in x86.
        self.stub(0xBB4A2E, 0)

    def floats(self, base, n):
        return struct.unpack("<%df" % n, self.em.mem_read(base, n * 4))

    def reference(self, data):
        assert len(data) == 72 and data[:4] != b"\xff" * 4
        self.reset(b"\x55\xaa" + data[:4] + b"\x55\xaa" + data)
        self.put(OBJ + 0x9C, 660)
        bp = STACK - 0x2000
        self.put(bp - 0x14, OBJ)
        self.run(0x82D0FE, end=0x82D12B)
        self.put(bp - 0xC, OBJ)
        self.run(0x8319B4, end=0x832292)
        return self.floats(0xE177A4, 4), self.floats(0xD91614, 4)

    def compare(self, data):
        ref = self.reference(data)
        assert (
            self.cursor == 80
            and self.tx == b"\x55\xaa" + ADC_PREFIX_QUERY + b"\x55\xaa" + ADC_RECORD_QUERY
        )
        values = adc_fields(data[:4], data)
        for i, row in enumerate(values):
            assert (row["zero"], row["gain"]) == (ref[0][i], ref[1][i])
        for first in (0, 1):
            for second in (0, 1):
                self.select(values, first, second)
        return values

    def select(self, values, first, second):
        """Verify paired ADC selection. Stop BEFORE the dispatch at 0x7094A3."""
        count = len(self.tx)
        self.run(0x709300, first, second, end=0x7094A3)
        assert len(self.tx) == count
        pair = (values[1 - first], values[3 - second])
        for address, key in ((0x18A0, "span"), (0x1820, "zero"), (0x1828, "gain")):
            assert self.floats(OBJ + address, 2) == tuple(row[key] for row in pair)
        # Second input at 2.5 V also changes the first threshold in this path.
        limits = self.floats(OBJ + 0x18A8, 2)
        expect = tuple(single(row["span"] * single(0.98)) for row in pair)
        assert limits == (expect if second else (expect[1], expect[1]))
        return limits


def verify(exe):
    native = Scale(exe)
    rng = Random(660)
    for i in range(256):
        offsets = [rng.uniform(-0.02, 0.02) for k in range(4)]
        factors = [rng.uniform(0.97, 1.03) for k in range(4)]
        readings = offsets + [
            z + (1 if i % 2 else -1) * t * g for z, t, g in zip(offsets, (9, 2.4, 9, 2.4), factors)
        ]
        data = struct.pack(
            "<8I", *[round(32768 * 50000 * (1 + v / s)) for v, s in zip(readings, [10, 2.5] * 4)]
        ) + struct.pack("<10I", *([32768 * 50000] * 10))
        native.compare(data)
    return 256


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("核对依赖断言，请勿使用 -O")
    parser = argparse.ArgumentParser(description="对照标定读取计算，不打开设备")
    parser.add_argument("exe", type=Path)
    print(f"通过 {verify(parser.parse_args().exe)} 组模拟标定核对，未连接设备。")
