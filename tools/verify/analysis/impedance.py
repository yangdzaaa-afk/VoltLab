"""Isolated 21.02 file records, element impedances and network calculation.

Only the known user-supplied executable is accepted. File reads are served from
a byte buffer. Standard x87 library operations use host math intrinsics.
"""

import csv
import math
import struct
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_EBP,
    UC_X86_REG_ECX,
    UC_X86_REG_EIP,
    UC_X86_REG_ESP,
    UC_X86_REG_FPCW,
)

from tools.verify.formats.archive import Archive
from voltlab.analysis.impedance.model import ELEMENTS, PRESETS, Circuit, element, preset
from voltlab.formats.imp_file import pack, unpack


class Elements(Archive):
    helpers = {
        0x47C9E0: ("ff", math.pow),
        0x51CA20: ("f", math.log),
        0x45C2C0: ("f", math.exp),
        0x45C300: ("f", math.sqrt),
        0x57E230: ("f", math.atan),
        0xBA55E0: ("d", math.cos),
        0xBA3EC0: ("d", math.sin),
        0xBA4004: ("d", math.sqrt),
        0xBA3CE0: ("d", math.exp),
        0xBA4EC0: ("d", math.log),
    }

    def __init__(self, exe):
        super().__init__(exe)
        pe = pefile.PE(str(exe), fast_load=True)
        image = pe.get_memory_mapped_image()
        em = self.em
        for addr, size in [
            (0x560000, 0x1000),
            (0x56E000, 0x7000),
            (0x579000, 0x2000),
            (0xC20000, 0x17000),
        ]:
            em.mem_map(addr, size)
            em.mem_write(addr, image[addr - 0x400000 : addr - 0x400000 + size])
        for addr in self.helpers:
            if not any(lo <= addr <= hi for lo, hi, perm in em.mem_regions()):
                em.mem_map(addr & ~4095, 4096)
            em.mem_write(addr, b"\xdd\x05" + struct.pack("<I", self.obj + 0xF000) + b"\xc3")
            em.hook_add(UC_HOOK_CODE, self.helper, None, addr, addr)
        self.em.hook_add(UC_HOOK_CODE, self.back, None, 0xBA52B0, 0xBA52B0)
        self.reset()
        self.set(self.obj + 0x358, self.x)

    def helper(self, em, addr, size, unused):
        fmt, fn = self.helpers[addr]
        args = struct.unpack(
            "<" + fmt, em.mem_read(em.reg_read(UC_X86_REG_ESP) + 4, struct.calcsize("<" + fmt))
        )
        v = fn(*args)
        if fmt[0] == "f":
            v = float(np.float32(v))
        self.set(self.obj + 0xF000, v, "d")

    def element(self, kind, omega, values, index=3):
        rec = self.x + index * 0x114
        self.set(rec + 0xC, kind)
        for i, x in enumerate(values):
            self.set(rec + 0x1C + i * 4, x, "f")
        sp = self.bp - 0x2000
        done = 0x57AFF0
        em = self.em
        em.mem_write(sp, struct.pack("<IIff", done, index, omega, math.sqrt(omega)))
        for reg, v in [
            (UC_X86_REG_EBP, self.bp),
            (UC_X86_REG_ESP, sp),
            (UC_X86_REG_FPCW, 0x37F),
            (UC_X86_REG_ECX, self.obj),
        ]:
            em.reg_write(reg, v)
        em.emu_start(0x5798F0, done, timeout=500000, count=20000)
        assert em.reg_read(UC_X86_REG_EIP) == done
        return complex(*struct.unpack("<ff", em.mem_read(rec + 0x64, 8)))

    def populate(self, raw):
        self.em.mem_write(self.x, bytes(21 * 276))
        self.raw = raw
        self.pos = 11
        self.trace = []
        self.set(self.obj + 0x5D4, self.y)
        self.set(self.obj + 0x430, self.obj + 0x150000)
        for site in (0xBA52B0, 0xBA4AA8):
            self.em.mem_write(site, b"\xc3")
        self.set(self.bp - 0x1C, self.obj)
        self.start(0x5608A1, 0x5609F5)
        assert self.pos == len(raw)
        return self.read(0x244)

    def back(self, em, addr, size, unused):
        ret, dst, n, count = struct.unpack("<IIII", em.mem_read(em.reg_read(UC_X86_REG_ESP), 16))
        assert 0 < n <= 276 and count == 1 and self.obj <= dst < self.obj + 0x200000 - n
        em.mem_write(dst, self.raw[self.pos : self.pos + n])
        self.pos += n

    def network(self, w):
        for i in range(3, self.read(0x244) + 1):
            kind = self.read(self.x - self.obj + i * 0x114 + 12)
            values = struct.unpack("<fff", self.em.mem_read(self.x + i * 0x114 + 28, 12))
            self.element(kind, w, values, i)
        self.em.reg_write(UC_X86_REG_ECX, self.obj)
        self.start(0x56E570, 0x5700D2)
        return complex(self.read(0x130, "f"), self.read(0x134, "f"))


def verify(exe, report):
    t = Elements(exe)
    rows = []

    def compare(kind, model, key, f, ref, observed):
        err = abs(observed - ref) / max(1e-20, abs(ref))
        rows.append([kind, model, key, f, ref.real, ref.imag, observed.real, observed.imag, err])

    rng = np.random.default_rng(660)
    freq = np.geomspace(1e-3, 1e6, 37)
    for index, (kind, (_, params)) in enumerate(ELEMENTS.items(), 1):
        for k in range(10):
            vals = [
                float(
                    np.float32(
                        rng.uniform(0.21, 0.98)
                        if p[0] in ("α", "n")
                        else np.clip(p[2] * np.exp(rng.uniform(-2.0, 2.0)), p[3], p[4])
                    )
                )
                for p in params
            ]
            expected = element(kind, 2j * np.pi * freq, vals, "chi21")[0]
            for f, z in zip(freq, expected):
                ref = t.element(index, 2 * np.pi * f, vals)
                compare("元件", kind, k + 1, f, ref, z)
    for key in PRESETS:
        raw = pack(preset(key))
        n = t.populate(raw)
        c = Circuit(unpack(raw))
        assert n == len(c.parts) + 2
        expected = c.solve(freq)
        for f, z in zip(freq, expected):
            ref = t.network(2 * np.pi * f)
            compare("文件与电路", key, 1, f, ref, z)
    with open(report, "w", encoding="utf-8-sig", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(
            (
                "类型",
                "模型",
                "组",
                "f / Hz",
                "21.02 Re",
                "21.02 Im",
                "VoltLab Re",
                "VoltLab Im",
                "相对误差",
            )
        )
        out.writerows(rows)
    assert all(math.isfinite(r[-1]) for r in rows)
    print(len(rows), "worst", max(rows, key=lambda r: r[-1]))
    assert max(r[-1] for r in rows) < 5e-6


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
