"""Bounded differential checks for the two 21.02 numerical baseline fits.

Run with python -m tools.verify.analysis.baseline <sample folder> <CSV file>.
Only pure numerical instructions and a local fabs(double) are used.
"""

import csv
from pathlib import Path
import struct
import sys

import numpy as np
import pefile
from unicorn.x86_const import (
    UC_X86_REG_EIP,
    UC_X86_REG_EBP,
    UC_X86_REG_ECX,
    UC_X86_REG_ESP,
    UC_X86_REG_FPCW,
)

from tools.verify.analysis.autopeak import Reference as PeakReference


class Reference(PeakReference):
    doc = 0x3000000
    bp = PeakReference.stack - 0x1000

    def __init__(self, exe):
        super().__init__(exe)
        pe = pefile.PE(str(exe), fast_load=True)
        base = pe.OPTIONAL_HEADER.ImageBase
        image = pe.get_memory_mapped_image()
        for addr, size in ((0x45B000, 0x2000), (0x504000, 0x1000), (0x5E7000, 0x1000)):
            self.em.mem_map(addr, size)
            self.em.mem_write(addr, image[addr - base : addr - base + size])
        self.em.mem_map(self.doc + 0x800000, 0x6000)
        self.em.mem_write(0xBA378F, bytes.fromhex("dd442404d9e1c3"))

    def fit(self, x, y, windows, order, method):
        if not 3 <= len(x) == len(y) <= 1500 or not 1 <= order <= 8 or not 1 <= len(windows) <= 5:
            raise ValueError("Short numerical samples only")
        if not np.isfinite([x, y]).all():
            raise ValueError("Finite data only")
        em = self.em
        bp = self.bp
        em.mem_write(bp - 0x3000, bytes(0x3000))

        def put(addr, v, fmt="i"):
            em.mem_write(addr, struct.pack("<" + fmt, v))

        def array(addr, n):
            return np.frombuffer(em.mem_read(addr, 4 * n), dtype="<f4").astype(float)

        for j, values in enumerate((x, y)):
            addr = self.buffers + j * 0x10000
            em.mem_write(addr, np.asarray(values, dtype="<f4").tobytes())
            put(self.doc + 0x805C90 + j * 8, addr)
        for j in range(5):
            put(bp - 0x11C + j * 4, self.buffers + (j + 2) * 0x10000)
        put(bp - 0xC10, self.doc)
        for offset, v in ((0x800A2C, 0), (0x800A30, len(x)), (0x8027C8, order), (0x8027D0, method)):
            put(self.doc + offset, v)
        fields = [(0xF0, 0x34), (0x24, 0x14), (0xFC, 0xC08), (0xF8, 0x30), (0x10, 0x20)]
        for (a, b), (lo, hi) in zip(fields, windows):
            put(bp - a, lo, "f")
            put(bp - b, hi, "f")
        for reg, v in ((UC_X86_REG_EBP, bp), (UC_X86_REG_ESP, bp - 0x4000), (UC_X86_REG_FPCW, 0x27F)):
            em.reg_write(reg, v)
        em.emu_start(0x504124, 0x50444C, timeout=15_000_000, count=90_000_000)
        if em.reg_read(UC_X86_REG_EIP) != 0x50444C:
            raise RuntimeError("Incomplete numerical block")
        used = struct.unpack("<i", em.mem_read(bp - 0x38, 4))[0]
        return array(self.buffers + 0x40000, used), array(self.buffers + 0x60000, len(x))

    def draw(self, x, y, line):
        if not 3 <= len(x) == len(y) <= 1500 or len(line) != 4 or not np.isfinite(line).all():
            raise ValueError("Only short finite drags")
        em = self.em
        em.mem_write(self.obj, bytes(0x1000))
        for j, src in enumerate((x, y)):
            addr = self.buffers + j * 0x10000
            em.mem_write(addr, np.asarray(src, dtype="<f4").tobytes())
            em.mem_write(self.obj + 0x94 + j * 4, struct.pack("<I", addr))
        em.mem_write(self.obj + 0x1C, struct.pack("<I", len(x)))
        for offset, v in zip((0x74, 0x84, 0x78, 0x88), line):
            em.mem_write(self.obj + offset, struct.pack("<f", v))
        em.mem_write(self.stack, struct.pack("<I", self.done))
        for reg, v in (
            (UC_X86_REG_ECX, self.obj),
            (UC_X86_REG_ESP, self.stack),
            (UC_X86_REG_FPCW, 0x27F),
        ):
            em.reg_write(reg, v)
        em.emu_start(
            0x5E7990 if np.float32(line[1]) == np.float32(line[3]) else 0x5E7780,
            self.done,
            timeout=3_000_000,
            count=1_000_000,
        )
        if em.reg_read(UC_X86_REG_EIP) != self.done:
            raise RuntimeError("Incomplete drag block")
        return np.frombuffer(em.mem_read(self.buffers + 0x10000, len(x) * 4), dtype="<f4").astype(float)


def cases(folder):
    from voltlab.formats.dataio import bundle
    from voltlab.analysis.processing import slices

    rng = np.random.default_rng(501605)
    for i in range(80):
        n = int(rng.integers(65, 119))
        x = np.linspace(-0.7, 0.4, n)
        if i % 2:
            x = x[::-1]
        y = (
            (0.5 + 0.25 * x + 0.08 * x**2 + rng.normal(0, 0.002, n))
            * 10.0 ** (-3 - i % 6)
            * (-1) ** (i // 2)
        )
        if i % 3 == 0:
            y[2] = 0
        yield "generated " + str(i + 1), x, y, 1 + i % 5, 1 + (i // 5) % 5
    for file in sorted(folder.glob("*.bin")):
        for name, (k, x, y, _) in bundle(file):
            if k not in ("t", "E", "C"):
                continue
            for j, s in enumerate(slices(name, k, x)):
                # Keep the quadratic-cost reference routine bounded. Use real
                # contiguous original samples, without interpolation or smoothing.
                begin = s.start
                end = min(s.stop, begin + 92)
                u, v = x[begin:end], y[begin:end]
                if len(u) < 60 or not np.all(np.diff(u)) or not np.any(v[:10]):
                    continue
                yield f"{name} / {j + 1}", u, v, 2, 1


def check(folder, dest):
    from voltlab.analysis.baselines import polynomial, drawn

    ref = Reference(folder / "chi660e.exe")
    rows = []

    def test(label, op, expected, actual):
        if expected.shape != actual.shape:
            raise AssertionError((label, op, expected.shape, actual.shape))
        error = abs(expected - actual)
        if not np.allclose(expected, actual, rtol=2.0e-6, atol=1.0e-18):
            raise AssertionError((label, op, len(actual), error.max(), np.argmax(error)))
        rows.append([label, op, len(actual), float(np.max(error)), int(np.count_nonzero(error))])

    for label, x, y, d, pairs in cases(folder):
        boundaries = np.linspace(4, len(x) - 5, pairs * 2, dtype=int).reshape((-1, 2))
        if pairs == 1:
            boundaries[0] = [len(x) // 3, 2 * len(x) // 3]
        windows = [sorted((x[i], x[j])) for i, j in boundaries]
        for j, kind in enumerate(("orthogonal", "grouped")):
            retained, fit = ref.fit(x, y, windows, d, j)
            result = polynomial(x, y, windows, d, kind)
            test(label, kind, np.r_[retained, fit], np.r_[x[result.included].astype("f"), result.values])
        a, b = len(x) // 5, 4 * len(x) // 5
        p, q = x[a] + (x[a + 1] - x[a]) * 0.27, x[b] + (x[b + 1] - x[b]) * 0.08
        for name, line in [
            ("forward", [p, y[a], q, y[b]]),
            ("back", [q, y[b], p, y[a]]),
            ("zero", [p, y[a], q, y[a]]),
        ]:
            test(label, name, ref.draw(x, y, line), drawn(x, y, line, "chi").difference)
    with dest.open("w", encoding="utf-8-sig", newline="") as out:
        report = csv.writer(out)
        report.writerow(["数值样本", "模式", "核对值数", "最大绝对差", "差异值数"])
        report.writerows(rows)
    print(
        len(rows),
        "groups",
        sum(r[2] for r in rows),
        "values",
        sum(not r[0].startswith("generated") for r in rows),
        "BIN groups",
        "max diff",
        max(r[3] for r in rows),
        "unequal",
        sum(r[4] for r in rows),
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]), Path(sys.argv[2]))
