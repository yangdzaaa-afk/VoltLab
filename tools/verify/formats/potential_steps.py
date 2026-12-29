"""Reconcile CA and CC step counts against CHI 21.02 archive and numerical routines."""

import argparse
from pathlib import Path

import numpy as np
import pefile

from voltlab.formats.chi_archive import unpack

from .archive import Archive, prefix, synthetic

# Field index, archive displacement, offset from EBP, first transfer instruction.
TRANSFERS = (
    (114, 0x268, 0x9E8, 0x4E01C4),
    (185, 0x310, 0x94C, 0x4E0471),
    (186, 0x31C, 0x924, 0x4E04F8),
    (187, 0x320, 0x920, 0x4E0507),
    (188, 0x324, 0x91C, 0x4E0516),
    (191, 0x334, 0x904, 0x4E0552),
    (192, 0x338, 0x900, 0x4E0561),
    (193, 0x340, 0x8FC, 0x4E0570),
    (197, 0x370, 0x8C8, 0x4E0624),
)


class StepHeader(Archive):
    def __init__(self, exe):
        super().__init__(exe)
        pe = pefile.PE(str(exe), fast_load=True)
        for addr, n in ((0x4E0000, 4096), (0x722000, 16384)):
            self.em.mem_map(addr, n)
            self.em.mem_write(addr, pe.get_data(addr - pe.OPTIONAL_HEADER.ImageBase, n))

    def compare(self, raw):
        record = unpack(raw)
        assert record.key in ("CA", "CC")
        tr = self.header(raw)
        self.set(self.bp + 8, self.obj)
        for index, src, dst, start in TRANSFERS:
            assert tr[index][1] == src
            self.start(start, start + 15)
            assert self.read(src) == self.read(self.bp - self.obj - dst)
        # Feed the saved interval and pulse width to the original step counter.
        # Run only the two pure arithmetic slices. They do not call the driver.
        ca = record.key == "CA"
        self.set(self.bp - (0x28 if ca else 0x44), self.obj)
        self.set(self.obj + 0x15FC, self.read(0x340))
        self.set(self.obj + 0x1614, self.read(0x370))
        self.start(*((0x72252C, 0x722568) if ca else (0x724AA0, 0x724ADC)))
        self.start(*((0x722EEE, 0x722F00) if ca else (0x725A7A, 0x725A8C)))
        n = self.read(0x1350)
        info = record.metadata
        assert n == self.read(0x268) == info["每段点数"]
        assert n * info["阶跃段数"] == self.read(0x258) == len(record.data)
        assert len(info["阶跃序列 / V vs. Ref."]) == info["阶跃段数"]
        return n, info["阶跃段数"]


def trial(key, width, dt, steps, positive):
    n = round(width / dt)
    p = [0, 0.15 if positive else -0.15, 0.3, -0.2, 0, 0, int(positive), steps, dt]
    raw = bytearray(synthetic(key, p, n * steps))
    _, offset = prefix(raw)
    a = np.frombuffer(raw, "<f4", 335, offset)
    a[197] = width
    a.view("<u4")[114] = n
    return bytes(raw)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    args = parser.parse_args()
    vm = StepHeader(args.exe)
    trials = segments = 0
    for key in ("CA", "CC"):
        file = args.exe.parent / (key.lower() + "1.bin")
        n, count = vm.compare(file.read_bytes())
        print(file.name, count, "segments x", n, "points")
        for width, dt in ((0.25, 0.001), (0.25, 0.00025), (0.5, 0.005), (1, 0.01), (0.3, 0.015)):
            for steps in (1, 2, 3, 7, 16):
                for positive in (True, False):
                    n, count = vm.compare(trial(key, width, dt, steps, positive))
                    assert count == steps and n == round(width / dt)
                    trials += 1
                    segments += steps
    print(trials, "additional traces,", segments, "synthetic steps checked")


if __name__ == "__main__":
    main()
