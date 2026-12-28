"""Check .sim interoperability in isolated memory and numerical CV benchmarks.

No native CV simulation, device access, model verification or UI is run.
"""

import csv
import struct
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EAX, UC_X86_REG_ESP

from tools.verify.formats.archive import Archive
from voltlab.analysis.simulation.chemistry import PRESETS, preset
from voltlab.analysis.simulation.model import simulate
from voltlab.formats.cv_file import HEADER, SIZE, pack, unpack


class Record(Archive):
    def __init__(self, exe):
        super().__init__(exe)
        a = pefile.PE(str(exe), fast_load=True).get_memory_mapped_image()
        self.em.mem_map(0x7F7000, 4096)
        self.em.mem_write(0x7F7000, a[0x3F7000:0x3F8000])
        self.em.mem_map(0xBA4000, 4096)
        self.em.mem_write(0xBA4270, bytes.fromhex("c3"))
        self.em.mem_write(0x7F7570, bytes.fromhex("c20800"))
        self.em.hook_add(UC_HOOK_CODE, self.transfer, None, 0x7F7570, 0x7F7570)
        self.em.hook_add(UC_HOOK_CODE, self.length, None, 0xBA4270, 0xBA4270)

    def transfer(self, em, addr, size, unused):
        if not self.saving:
            return self.copy(em, addr, size, unused)
        ptr = em.reg_read(UC_X86_REG_ESP)
        src, n = struct.unpack("<II", em.mem_read(ptr + 4, 8))
        assert self.obj <= src < self.obj + 0x200000 - n and 0 <= n < 200
        self.output.extend(em.mem_read(src, n))

    def length(self, em, addr, size, unused):
        p = em.reg_read(UC_X86_REG_ESP)
        src = struct.unpack("<I", em.mem_read(p + 4, 4))[0]
        assert src == self.bp - 0x80654
        em.reg_write(UC_X86_REG_EAX, bytes(em.mem_read(src, 200)).index(0))

    def compare(self, content):
        self.reset()
        self.saving = False
        self.raw = content
        self.trace = []
        self.pos = 0
        self.set(self.bp - 0x430, self.obj)
        self.start(0x7F7087, 0x7F73EE)
        assert len(self.raw) == self.pos
        header = HEADER.unpack_from(content)
        for off, n in zip([0x7C, 0x74, 0xB0, 0xAC, 0xB8, 0xBC, 0xA8], header[:7]):
            assert (self.read(off) & 65535) == n
        for off, x in zip(
            [0x35C, 0x360, 0x364, 0x368, 0x334, 0x338, 0x33C, 0x344, 0x348, 0x34C, 0x350, 0x354, 0x358],
            header[7:],
        ):
            assert self.read(off, "f") == x
        cfg = unpack(content)
        for i, s in enumerate(cfg["species"], 1):
            np.testing.assert_allclose(
                [self.read(base + i * 4, "f") for base in [0x414, 0x43C]], [s["c"], s["d"]]
            )
        for i, s in enumerate(cfg["steps"], 1):
            np.testing.assert_allclose(
                [self.read(base + i * 4, "f") for base in [0x36C, 0x3A4, 0x3DC]],
                [s["k"], s["p"], s["alpha"]],
            )
        text = bytes(self.em.mem_read(self.bp - 0x424, len(content) - SIZE))
        assert text == content[SIZE:]
        self.saving = True
        self.output = bytearray()
        self.em.mem_write(self.bp - 0x80654, text + b"\0")
        self.set(self.bp - 0x80668, self.obj)
        self.start(0x7F7B04, 0x7F7E76)
        assert bytes(self.output) == content
        return len(self.trace)


def benchmark():
    for system in ("diffusion", "surface"):
        for grid in ("fast", "normal", "fine"):
            for rate in [0.01, 0.1, 1, 10]:
                o = preset("E", system)
                o.update(grid=grid, equilibrium=True, rate=rate)
                o["steps"][0]["k"] = 1.0e4 if system == "diffusion" else 1.0e7
                q = simulate(o)
                value = float(max(q["i"]) / q["factor"])
                target = 0.4463 if system == "diffusion" else 0.25
                error = abs(value / target - 1)
                balance = max(abs(q["profiles"].sum(axis=2).flatten() / q["initial"].sum() - 1))
                assert error < dict(fast=0.002, normal=0.0006, fine=0.00015)[grid], error
                assert balance < 1.0e-7, balance
                yield [system, grid, rate, value, target, error, balance]


def main(exe, path):
    ref = Record(exe)
    count = 0
    for key in PRESETS:
        for system in ("diffusion", "surface"):
            if system == "surface" and key == "EC₂":
                continue
            o = preset(key, system)
            o.update(ru=57.0, cdl=1.5, dimensionless=bool(count % 3), step=0.004)
            n = ref.compare(pack(o))
            count += 1
    print(count, "constructed .sim records,", n, "read fields each. 21.02 numerical read/write exact")
    values = list(benchmark())
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        out = csv.writer(f)
        out.writerow(
            [
                "system",
                "grid",
                "V/sec",
                "computed",
                "reference",
                "relative error",
                "max conservation error",
            ]
        )
        out.writerows(values)
    print(
        len(values), "benchmarks against ideal limits. Largest relative error", max(v[5] for v in values)
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
