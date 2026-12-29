"""Reconcile the native FTACV acquisition and BIN reopening coordinates offline."""

import argparse
from pathlib import Path

import numpy as np

from voltlab.acquisition.checks.fourier import ftacv
from voltlab.data.fourier import PERIODS, REOPENED, Sampling
from voltlab.formats.dataio import binary_bundle

from .archive import Archive, prefix, synthetic


def record(plan, stored):
    p = [plan.start, plan.end, 0, 0, 0, 0, int(plan.increment > 0), plan.segments, plan.increment]
    raw = bytearray(synthetic("FTACV", p, plan.count, stored=stored))
    _, pos = prefix(raw)
    header = np.frombuffer(raw, "<f4", 335, pos)
    header[[199, 201, 202]] = plan.points, plan.amplitude, plan.frequency
    return bytes(raw)


class FileHeader(Archive):
    def __init__(self, exe):
        super().__init__(exe)
        # 0x4DFB24 stack object at EBP - 0xD9C, populated from the archive.
        import pefile

        pe = pefile.PE(str(exe), fast_load=True)
        self.em.mem_map(0x4E0000, 4096)
        self.em.mem_write(0x4E0000, pe.get_data(0x4E0000 - pe.OPTIONAL_HEADER.ImageBase, 4096))

    def check(self, raw, p):
        addresses = self.header(raw)
        self.set(self.bp + 8, self.obj)
        for index, source, dest, lo, value in (
            (185, 0x310, 0x450, 0x4E0474, p.start),
            (186, 0x31C, 0x478, 0x4E04FB, p.end),
            (192, 0x338, 0x49C, 0x4E0564, p.segments),
            (199, 0x37C, 0x4E0, 0x4E0654, p.points),
            (201, 0x384, 0x4E8, 0x4E0672, p.amplitude),
            (202, 0x388, 0x4EC, 0x4E0681, p.frequency),
            (291, 0x470, 0x5BC, 0x4E0A1A, p.count),
        ):
            assert addresses[index][1] == source
            self.start(lo - 3, lo + 12)
            assert self.read(self.bp - self.obj - 0xD9C + dest, "f") == value
        _, _, y = self.columns()
        x_old = self.coordinates()
        ((name, (_, x, current, _)),) = binary_bundle("test.bin", raw)
        assert Sampling.from_metadata(name.metadata) == Sampling(
            p.points, p.frequency, p.count, p.segments
        )
        np.testing.assert_array_equal(name.source[REOPENED], x_old)
        np.testing.assert_array_equal(x, [p.potential(i) for i in range(p.count)])
        np.testing.assert_array_equal(y[:, 0], current)
        return name.metadata["原厂重开最大差 / mV"]


def verify(exe):
    reader = FileHeader(exe)
    count = samples = 0
    worst = 0.0
    for j, points in enumerate(PERIODS):
        for segments in (1, 2):
            start, end = (0.8, -0.2) if j == 0 else (-0.51, 0.21) if j % 2 else (0.76, 0.04)
            p = ftacv(start, end, 0.01, j + 1, points, 8192 if j % 2 == 0 else 16384, segments)
            difference = reader.check(record(p, (j + segments) % 2 == 0), p)
            worst = max(worst, difference)
            samples += p.count
            count += 1
    print(f"BIN FTACV cases={count} points={samples} maximum native axis separation={worst:.6g} mV")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
