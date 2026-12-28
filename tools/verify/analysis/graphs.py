"""Offline differential checks for CHI660E 21.02 numerical graph transforms.

Only isolated arithmetic on bounded memory arrays is executed. No dialog,
instrument, operating system or file interfaces are mapped into the emulator.
"""

import csv
import struct
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn.x86_const import (
    UC_X86_REG_ECX,
    UC_X86_REG_EIP,
    UC_X86_REG_EBP,
    UC_X86_REG_ESP,
    UC_X86_REG_FPCW,
)

from tools.verify.analysis.autopeak import Reference as PeakReference


class Reference(PeakReference):
    doc = 0x3000000
    bp = PeakReference.stack - 0x1000
    data = PeakReference.buffers + 0x130000

    def __init__(self, exe):
        super().__init__(exe)
        pe = pefile.PE(str(exe), fast_load=True)
        image = pe.get_memory_mapped_image()
        base = pe.OPTIONAL_HEADER.ImageBase
        for addr, n in (
            (0x438000, 1),
            (0x45C000, 1),
            (0x4FD000, 3),
            (0x532000, 1),
            (0xBA4000, 1),
            (0xBB6000, 1),
            (0xD3A000, 1),
            (0xC2B000, 1),
        ):
            self.em.mem_map(addr, n * 4096)
            self.em.mem_write(addr, image[addr - base : addr - base + n * 4096])
        self.em.mem_map(self.doc + 0x800000, 0x6000)
        self.em.mem_map(0x1094000, 4096)
        self.put(0x10949F8, 1)

    def put(self, addr, v, fmt="i"):
        self.em.mem_write(addr, struct.pack("<" + fmt, v))

    def get(self, addr, fmt="f"):
        return self.read(addr - self.obj, fmt)

    def execute(self, begin, stop):
        em = self.em
        for reg, v in (
            (UC_X86_REG_EBP, self.bp),
            (UC_X86_REG_ESP, self.bp - 0x6000),
            (UC_X86_REG_ECX, self.obj),
            (UC_X86_REG_FPCW, 0x27F),
        ):
            em.reg_write(reg, v)
        em.emu_start(begin, stop, timeout=6_000_000, count=10_000_000)
        if em.reg_read(UC_X86_REG_EIP) != stop:
            raise RuntimeError(f"Arithmetic block incomplete at {em.reg_read(UC_X86_REG_EIP):x}")

    def populate(self, x, y):
        if not 3 <= len(x) == len(y) < 12000 or not np.isfinite([x, y]).all():
            raise ValueError("Only short finite pairs are accepted")
        self.em.mem_write(self.bp - 0x5000, bytes(0x5100))
        for j, src in enumerate((x, None, y, None)):
            addr = self.data + j * 0x10000
            self.put(self.doc + 0x805C90 + 4 * j, addr)
            if src is not None:
                self.em.mem_write(addr, np.asarray(src, dtype="<f4").tobytes())
        self.put(self.doc + 0x8008D0, len(x))

    def arrays(self, n):
        if not 1 <= n < 12000:
            raise ValueError("Empty or excessive result")
        return np.array(
            [np.frombuffer(self.em.mem_read(self.data + j * 0x10000, n * 4), dtype="<f4") for j in (1, 3)]
        )

    def polarization(self, x, y, width, area):
        self.populate(x, y)
        self.put(self.bp - 0xB8, self.doc)
        self.put(self.doc + 0x800AF8, max(x), "f")
        self.put(self.doc + 0x800AFC, min(x), "f")
        self.put(self.doc + 0x8029BC, width, "f")
        self.put(self.doc + 0x800690, int(bool(area)))
        self.put(self.doc + 0x800C18, area, "f")
        self.execute(0x4FF13A, 0x4FF333)
        center = self.get(self.doc + 0x8029B8)
        self.put(self.bp - 0x40, center, "f")
        self.put(self.bp - 0x3C, width, "f")
        self.execute(0x4FF378, 0x4FF6D1)
        return center, self.arrays(self.get(self.bp - 0x2C, "i"))

    def line(self, x, y):
        self.populate(x, y)
        self.put(self.obj + 0xAE8, self.data)
        self.put(self.obj + 0xAEC, self.data + 0x20000)
        self.em.mem_write(self.bp - 0x6000, struct.pack("<III", self.done, 0, len(x)))
        self.execute(0x459E60, self.done)
        vals = [self.read(k) for k in (0x1BC, 0x1C0, 0x1C4)]
        self.put(self.obj + 0x18C, vals[0], "f")
        self.put(self.bp - 0xCB0, self.obj)
        self.execute(0x532E35, 0x532EB1)
        return vals + [self.read(0x18C)]

    def point(self, index, rate, rpm, current, potential):
        self.put(self.bp - 0x3E0, self.doc)
        self.put(self.bp - 0x344, 0)
        for j, v in enumerate((potential, current, rate, rpm)):
            self.put(self.doc + 0x8029C0 + j * 4, v, "f")
        self.execute([0x4FDA00, 0x4FDA43, 0x4FDA92, 0x4FDAD5, 0x4FDB31][index], 0x4FDB9F)
        return self.get(self.bp - 0x334), self.get(self.bp - 0x1A4)

    def delta(self, x, y, e1, e2):
        self.populate(x, y)
        for k, v in (
            (0x4C98, self.doc),
            (0x4A3C, len(x)),
            (0x46F0, self.data),
            (0x46EC, self.data + 0x20000),
        ):
            self.put(self.bp - k, v)
        self.put(self.bp + 8, e1, "f")
        self.put(self.bp + 12, e2, "f")
        self.execute(0x4FE2D0, 0x4FE4FE)
        return self.get(self.bp - 0x20, "i"), self.get(self.bp - 0x1C, "i"), self.get(self.doc + 0x8029C4)

    def semilog(self, x, y, step, span, sign, lo, hi):
        peaks = self.run(x, y, "sigmoid", span, step, sign)
        self.populate(x, y)
        self.put(self.bp - 0xBC8, self.doc)
        self.put(self.bp - 0xC4, self.buffers + 0x60000)
        self.put(self.doc + 0x800B18, step, "f")
        self.put(self.bp - 0x34, lo, "f")
        self.put(self.bp - 0xBBC, hi, "f")
        for j, peak in enumerate(peaks):
            if peak[2] and lo <= peak[0] <= hi:
                left, right = [self.read(k + j * 4, "i") for k in (0x8C, 0x104)]
                self.put(self.bp - 0xB28, left)
                self.put(self.bp - 0xAB0, right)
                self.put(self.doc + 0x8029C4, peak[2], "f")
                self.execute(0x4FEDCD, 0x4FEFCC)
                return (left, right, peak[2]), self.arrays(self.get(self.bp - 0xBC4, "i"))
        raise ValueError("No wave")


def check(folder, dest):
    from voltlab.analysis.peaks.transforms import (
        current_difference,
        polarization,
        rp,
        fit_line,
        graph_point,
        semilog,
    )
    from voltlab.analysis.peaks.autopeak import detect
    from voltlab.formats.dataio import bundle
    from voltlab.analysis.measure import branches

    ref = Reference(folder / "chi660e.exe")
    rng = np.random.default_rng(6713)
    rows = []

    def compare(name, kind, reference, actual):
        a = np.ravel(np.array(reference, dtype=float))
        b = np.ravel(np.array(actual, dtype=float))
        if a.shape != b.shape or not np.allclose(a, b, rtol=2.0e-6, atol=1.0e-18):
            raise AssertionError((name, kind, a.shape, b.shape, a[:6], b[:6]))
        rows.append([name, kind, len(a), np.max(abs(a - b)), np.count_nonzero(a != b)])

    def test_delta(label, x, y):
        e1, e2 = x[len(x) // 4], x[3 * len(x) // 4]
        if np.float32(y[len(x) // 4]) != np.float32(y[3 * len(x) // 4]):
            compare(label, "两点电流差", ref.delta(x, y, e1, e2), current_difference(x, y, e1, e2))

    def test_wave(label, x, y, step, sign, span, lo, hi):
        peaks = detect(x, y, span, "sigmoid", "up" if sign > 0 else "down")
        wave = next((p for p in peaks if lo <= x[p.apex] <= hi), None)
        if wave is None:
            return False
        abc, expected = ref.semilog(x, y, step, span, sign, lo, hi)
        a, b, *_ = semilog(x, y, wave, lo, hi, True)
        compare(label, "波参数", abc, [wave.left, wave.right, wave.current])
        compare(label, "半对数", expected, [a, b])
        return True

    for n in range(100):
        label = f"generated {n + 1}"
        s = (-1) ** n
        direction = (-1) ** (n // 2)
        step = [0.0005, 0.001, 0.002, 0.004, 0.005][n % 5]
        scale = 10.0 ** (-3 - n % 6)
        x = direction * np.arange(-0.32, 0.32 + 0.5 * step, step)
        e0 = rng.uniform(-0.15, 0.15)
        y = scale * s * ((x - e0) + rng.normal(0, 0.0002, len(x)))
        width = [0.03, 0.042, 0.027, 0.08][n % 4]
        area = 0.0 if n % 3 == 0 else rng.uniform(0.01, 2.5)
        target, pair = ref.polarization(x, y, width, area)
        center, u, v = polarization(x, y, width, area)
        compare(label, "过零与取点", np.r_[target, pair.ravel()], np.r_[center, u, v])
        line = fit_line(u, v)
        compare(label, "拟合与极化电阻", ref.line(u, v), [*line, rp(line[0])])
        test_delta(label, x, y)
        rate, rpm, ip, ep = rng.uniform(0.001, 0.85), rng.integers(100, 6500), scale * s, e0
        for j, k in enumerate(("rate", "sqrt", "log", "levich", "kl")):
            compare(label, k, ref.point(j, rate, rpm, ip, ep), graph_point(k, rate, rpm, ip, ep))
        z = (
            s
            * scale
            * (0.25 + 1 / (1 + np.exp(-x * direction / rng.uniform(0.016, 0.028))) + 0.21 * x * direction)
        )
        limit = [0.12, 0.08, 0.24, 0.18][n % 4]
        if not test_wave(label, x, z, step, s, 0.38, -limit, limit):
            raise AssertionError((label, "波形未检出"))

    for file in sorted(folder.glob("*.bin")):
        for name, (kind, x, y, _) in bundle(file):
            if kind != "E" or len(x) < 10:
                continue
            for j, segment in enumerate(branches(x)):
                xx, yy = x[segment], y[segment]
                label = f"{name} / {j + 1}"
                if len(xx) < 10 or len(xx) > 11999 or not np.all(np.diff(xx)):
                    continue
                test_delta(label, xx, yy)
                step = abs(xx[-1] - xx[0]) / (len(xx) - 1)
                if len(xx) > 1500 or not np.allclose(abs(np.diff(xx)), step, rtol=2e-5, atol=1e-10):
                    continue
                for sign in (1, -1):
                    test_wave(label + f" / {sign}", xx, yy, step, sign, 0.5, min(xx), max(xx))

    with dest.open("w", encoding="utf-8-sig", newline="") as out:
        report = csv.writer(out)
        report.writerow(["输入", "计算项目", "对照数", "最大绝对差", "非逐值相等数"])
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
