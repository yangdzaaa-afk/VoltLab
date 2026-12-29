"""Replay the FTACV numerical text-export path with synthetic input, no file I/O.

Only native numerical instructions run in Unicorn. The operating system,
formatters, and text writers are never called. Stop before unresolvable bands.
"""

import argparse
import struct
from pathlib import Path

import numpy as np
from unicorn import UC_HOOK_CODE

from tools.verify.acquisition.transport import OBJ, STACK, NativeTransport
from voltlab.analysis.fourier import legacy
from voltlab.data.fourier import PERIODS, TOTALS, orders

X, Y, U, V, Z, R, I = [0x03000000 + 0x100000 * k for k in range(7)]
BP = STACK - 0x2000
END = (0x5A8F4B, 0x5A91CB, 0x5A96D6, 0x5A9AB7, 0x5A9EB4, 0x5AA2B0, 0x5AA6AD, 0x5AAAA9)


class Export(NativeTransport):
    def __init__(self, exe):
        super().__init__(exe)
        for lo, hi in (
            (0x455CA0, 0x455E83),
            (0x457200, 0x4575FC),
            (0x41D500, 0x41D53F),
            (0xC14B80, 0xC14BE0),
            (0x5A8B87, 0x5AAAB3),
        ):
            self.load(lo, hi)
        for addr in (X, Y, U, V, Z, R, I):
            self.map_pages(addr, addr + 65536 * 4)
        for f in (0xBA36B8, 0xBA3699, 0xBA366B, 0x5AAD50, 0x5AAEC0, 0x5B4D60, 0x5B4EA0):
            self.stub(f, 2 if f in (0x5B4D60, 0x5B4EA0) else 0)
        # Isolated equivalents of system sin(double) and fabs(double).
        for addr, inst in ((0xBA3EC0, "dd442404d9fec3"), (0xBA378F, "dd442404d9e1c3")):
            self.map_pages(addr, addr + 7)
            self.em.mem_write(addr, bytes.fromhex(inst))
        for stop in END:
            self.em.hook_add(UC_HOOK_CODE, self.save, begin=stop, end=stop)

    def save(self, em, addr, *_):
        # A reused translated block can otherwise continue past a changed end.
        if addr == self.stop:
            em.emu_stop()
            return
        count = self.get(BP - 0x17C)
        self.out.append((self.take(U, count), self.take(V, count)))

    def take(self, ptr, n):
        return np.frombuffer(self.em.mem_read(ptr, n * 4), dtype="<f4")

    def go(self, x, y, p, seg=1, k=6):
        self.reset()
        self.out = []
        n = len(y)
        for off, ptr in ((0xCEC, OBJ), (0x198, Z), (0x194, R), (0x190, I)):
            self.put(BP - off, ptr)
        for off, value in ((0xD34, X), (0xD38, Y), (0xD48, U), (0xD4C, V), (0x3A4, n)):
            self.put(OBJ + off, value)
        for off, value in ((0x49C, seg), (0x4E0, p), (0x5BC, n)):
            self.em.mem_write(OBJ + off, struct.pack("<f", value))
        self.em.mem_write(X, np.asarray(x, dtype="<f4").tobytes())
        self.em.mem_write(Y, np.asarray(y, dtype="<f4").tobytes())
        self.stop = END[k + 1]
        self.run(0x5A8B87, end=self.stop, limit=20000 * n)
        self.stop = 0
        self.save(self.em, END[k + 1])
        return self.out


def fixture(n, p, segments, seed):
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=float)
    x = (
        np.interp(t, [0, n // segments, n], [-0.2, 0.8, -0.2])
        if segments == 2
        else np.linspace(0.8, -0.2, n, endpoint=False)
    )
    phase = 2 * np.pi * t / p
    y = 0.1 * x + 0.05 * x * x + rng.normal(0, 0.05, n)
    for k in orders(p):
        y += np.sin(phase * k + rng.uniform(0, 2 * np.pi)) * (1 + x) / k
    return x, y * 10.0 ** (-3 - seed % 6)


def verify(exe):
    runner = Export(exe)
    curves = readings = 0
    worst = 0.0
    cases = [(TOTALS[0], p, segments) for p in PERIODS for segments in (1, 2)]
    cases.extend([(16384, 16, 1), (32768, 128, 2), (65536, 64, 2)])
    for seed, (n, p, segments) in enumerate(cases):
        x, y = fixture(n, p, segments, seed)
        original = runner.go(x, y, p, segments, len(orders(p)))
        ours = legacy(x, y, p, segments)
        assert len(original) == len(orders(p)) + 2
        for result, (voltage, current) in zip(ours, original, strict=True):
            np.testing.assert_array_equal(result.x, voltage)
            err = float(np.max(np.abs(result.y - current)) / np.max(np.abs(y)))
            assert err <= 2e-6, (seed, n, p, segments, result.block, err)
            worst = max(worst, err)
            curves += 1
            readings += len(current)
    print(
        f"FTACV export cases={len(cases)} curves={curves} samples={readings} max_abs_err/input_max={worst:.4g}"
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    verify(parser.parse_args().exe)
