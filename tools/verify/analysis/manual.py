"""Compare manual anchors with isolated arithmetic routines in the supplied 21.02 image.
No instrument, files or user interface calls from emulated code.
"""

import csv
from pathlib import Path
import struct
import sys

import numpy as np
import pefile
from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP, UC_X86_REG_FPCW

from tools.verify.analysis.autopeak import Reference as PeakReference
from voltlab.analysis.peaks.manual_peak import mark
from voltlab.analysis.measure import branches
from voltlab.formats.dataio import bundle


class Reference(PeakReference):
    def __init__(self, exe):
        super().__init__(exe)
        pe = pefile.PE(str(exe), fast_load=True)
        base = pe.OPTIONAL_HEADER.ImageBase
        image = pe.get_memory_mapped_image()
        self.em.mem_map(0x5E6000, 0x3000)
        self.em.mem_write(0x5E6000, image[0x5E6000 - base : 0x5E9000 - base])

    def measure(self, x, y, shape, lines):
        if not 6 <= len(x) == len(y) < 12000:
            raise ValueError("Short numerical cases only")
        em = self.em
        em.mem_write(self.obj, bytes(0x1000))

        def write(off, value, typ="i"):
            em.mem_write(self.obj + off, struct.pack("<" + typ, value))

        for i, points in enumerate((x, y)):
            addr = self.buffers + 0x10000 * i
            em.mem_write(addr, np.asarray(points, dtype="<f4").tobytes())
            write(0x94 + 4 * i, addr)
        write(0x1C, len(x))
        write(8, 1)
        write(0x20, ["gaussian", "diffusion", "sigmoid"].index(shape))
        for i, line in enumerate(lines):
            for j, value in enumerate(line):
                write(0x74 + 8 * i + 4 * (j // 2) + 16 * (j % 2), value, "f")
        if shape == "sigmoid":
            xx = np.asarray(x)
            points = sorted(
                (int(np.argmin(np.abs(xx - u))), v) for l in lines for u, v in zip(l[::2], l[1::2])
            )
            write(0x4C, float(points[0][1] > points[-1][1]), "f")
        em.mem_write(self.stack, struct.pack("<I", self.done))
        for reg, v in [
            (UC_X86_REG_ECX, self.obj),
            (UC_X86_REG_ESP, self.stack),
            (UC_X86_REG_FPCW, 0x37F),
        ]:
            em.reg_write(reg, v)
        em.emu_start(0x5E6FE0, self.done, timeout=6_000_000, count=10_000_000)
        if em.reg_read(UC_X86_REG_EIP) != self.done:
            raise RuntimeError("Incomplete arithmetic")
        output = [self.read(k, "i") for k in (0x3C, 0x48 if shape == "sigmoid" else 0x40, 0x30)] + [
            self.read(0x64)
        ]
        if shape == "sigmoid":
            return output + [self.read(0x70)]
        return (
            output
            + [self.read(0x6C), self.read(0x34, "i")]
            + ([self.read(0x38, "i")] if shape == "gaussian" else [])
        )


def compare(ref, x, y, shape, lines):
    m = mark(x, y, shape, lines)
    got = [m.first, m.last, m.apex, m.height]
    if m.area is None:
        got.append(m.base)
    else:
        got.extend([m.area, m.half])
        if m.other is not None:
            got.append(m.other)
    target = ref.measure(x, y, shape, lines)
    return got, target


def cases(folder):
    rng = np.random.default_rng(66002102)
    for i in range(90):
        x = np.cumsum(rng.uniform(0.25, 1.0, 420)) * 0.003
        if i % 2:
            x = x[::-1].copy()
        sign = (-1) ** (i // 2)
        power = 10.0 ** (-3 - i % 7)
        center = x[206] + rng.uniform(-0.08, 0.08)
        baseline = 0.3 * x + rng.uniform(-1.0, 1.0)
        for shape in ("gaussian", "diffusion", "sigmoid"):
            if shape == "sigmoid":
                y = power * (baseline + sign / (1 + np.exp((center - x) / 0.022)))
                lines = [[x[l], y[l], x[r], y[r]] for l, r in ((8, 52), (332, 399))]
            else:
                y = power * (
                    baseline
                    + sign * np.exp(-(((x - center) / 0.048) ** 2))
                    + rng.normal(0, 0.015, len(x))
                )
                lines = [[x[14] + 0.0002, y[14] - 0.05 * power, x[367] - 0.0002, y[367] + 0.03 * power]]
            if i % 3 == 1:
                lines = [l[2:] + l[:2] for l in lines[::-1]]
            yield f"generated {i}", shape, x, y, lines
    for file in sorted(folder.glob("*.bin")):
        for name, (kind, x, y, _) in bundle(file):
            if kind not in ("E", "t") or len(x) < 51:
                continue
            for segment, scope in enumerate(branches(x) if kind == "E" else [slice(None)]):
                u, v = x[scope], y[scope]
                if not 51 <= len(u) <= 11999 or u[0] == u[-1]:
                    continue
                for shape in ("gaussian", "diffusion"):
                    for a, b in [(0, -1), (11, -15)]:
                        anchors = [u[a], v[a], u[b], v[b]]
                        yield f"{name} / {segment + 1} / {a}", shape, u, v, [anchors]


def check(folder, dest):
    ref = Reference(folder / "chi660e.exe")
    rows = []
    for case, shape, x, y, lines in cases(folder):
        got, target = compare(ref, x, y, shape, lines)
        delta = np.abs(np.array(got) - np.array(target))
        if not np.allclose(got, target, rtol=2e-6, atol=1e-20):
            raise AssertionError((case, shape, got, target))
        rows.append([case, shape, len(x), len(got), target[2], target[3], target[4], max(delta)])
    with dest.open("w", encoding="utf-8-sig", newline="") as out:
        f = csv.writer(out)
        f.writerow(
            [
                "样本",
                "形状",
                "信号点数",
                "比对数",
                "原厂峰索引（从零开始）",
                "净高 A",
                "有符号面积或波前基线",
                "最大绝对差",
            ]
        )
        f.writerows(rows)
    print(
        len(rows),
        "cases",
        sum(r[3] for r in rows),
        "measurements",
        "max absolute diff",
        max(r[-1] for r in rows),
    )
    for s in ("gaussian", "diffusion", "sigmoid"):
        print(s, sum(r[1] == s for r in rows))


if __name__ == "__main__":
    check(Path(sys.argv[1]), Path(sys.argv[2]))
