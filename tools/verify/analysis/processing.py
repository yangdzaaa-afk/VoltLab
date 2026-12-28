"""Development-only comparison with CHI 21.02 offline data-processing routines."""

import csv
import struct
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP, UC_X86_REG_FPCW

from tools.verify.analysis.autopeak import Reference


class Numeric(Reference):
    def __init__(self, exe):
        super().__init__(exe)
        pe = pefile.PE(str(exe), fast_load=True)
        image = pe.get_memory_mapped_image()
        base = pe.OPTIONAL_HEADER.ImageBase
        self.em.mem_map(0x455000, 0x2000)
        self.em.mem_write(0x455000, image[0x455000 - base : 0x457000 - base])
        # Local, finite floating point helpers: sin(double), sqrt(float).
        self.em.mem_write(0xBA3EC0, bytes.fromhex("dd442404d9fec3"))
        self.em.mem_map(0x45C000, 0x1000)
        self.em.mem_write(0x45C300, bytes.fromhex("d9442404d9fac3"))

    def process(self, y, operation, step=0.01, points=9, order=1, cutoff=8, scale=2):
        if not 8 <= len(y) <= 2000 or not np.isfinite(y).all() or not np.isfinite(step) or step == 0:
            raise ValueError("Only short finite traces")
        if points not in range(5, 50, 2) or order not in range(1, 6) or scale not in (2, 4, 8):
            raise ValueError("Invalid trial parameters")
        entry = {
            "smooth": 0x455300,
            "lowpass": 0x455300,
            "derivative": 0x455E90,
            "integral": 0x455F90,
            "semiintegral": 0x456080,
            "semiderivative": 0x456080,
            "interpolate": 0x456720,
            "fft": 0x456D50,
        }[operation]
        em = self.em
        em.mem_write(self.obj, bytes(0x10000))
        for i in range(6):
            addr = self.buffers + i * 0x30000
            em.mem_write(self.obj + 0xAE8 + i * 4, struct.pack("<I", addr))
            em.mem_write(addr, bytes(0x30000))
        for offset, v in [(0x184, step), (0x180, 1.0), (0x1A0, cutoff)]:
            em.mem_write(self.obj + offset, struct.pack("<f", v))
        for offset, v in [
            (0x28, 11),
            (0x44, points),
            (0x48, points),
            (0x4C, order),
            (0x40, int(operation == "lowpass")),
            (0x50, int(operation == "semiintegral")),
            (0x54, 0),
        ]:
            em.mem_write(self.obj + offset, struct.pack("<I", v))
        pointer = self.buffers + 0x30000
        em.mem_write(pointer, np.asarray(y, dtype="<f4").tobytes())
        em.mem_write(self.stack, struct.pack("<IIII", self.done, 0, len(y), scale))
        em.reg_write(UC_X86_REG_ECX, self.obj)
        em.reg_write(UC_X86_REG_ESP, self.stack)
        em.reg_write(UC_X86_REG_FPCW, 0x37F)
        em.emu_start(entry, self.done, timeout=5000000, count=35000000)
        if em.reg_read(UC_X86_REG_EIP) != self.done:
            raise RuntimeError("Reference numerical routine did not return")
        count = len(y)
        if operation == "interpolate":
            count *= scale
        if operation == "fft":
            count = self.read(0x30, "i")
        if not 1 <= count <= 16000:
            raise ValueError("Invalid return length")
        return np.frombuffer(em.mem_read(pointer, 4 * count), "<f4").astype(float)


def trials(folder):
    from voltlab.formats.dataio import bundle

    for sample in ["cv1", "cv4", "lsv1", "swv1", "dpv1", "npv1", "it1", "dpa1"]:
        n, (_, x, y, _) = bundle(folder / (sample + ".bin"))[0]
        step = abs(x[1] - x[0])
        if n.technique == "CV":
            for i, s in enumerate(np.split(y, 2)):
                yield sample + "-" + str(i + 1), s[:320], step
        else:
            yield sample, y[:320], step
    rng = np.random.default_rng(321)
    for size in [91, 128, 255, 256]:
        x = np.arange(size) / size
        y = 0.1 + 0.3 * x + np.sin(x * 15) + 0.02 * rng.normal(size=size)
        yield "合成" + str(size), y, 1 / size


def check(folder, output):
    from voltlab.analysis import signals

    reference = Numeric(folder / "chi660e.exe")
    log = []
    for name, y, step in trials(folder):

        def trial(op, new, window=9, order=1, cutoff=1.0, scale=2):
            old = reference.process(y, op, step, window, order, cutoff, scale)[: len(new)]
            largest = float(np.max(abs(old)))
            error = float(np.max(abs(new - old)))
            fraction = error / max(largest, 1e-38)
            tolerance = 2e-6 if op in ("lowpass", "interpolate", "fft") else 1e-7
            log.append(
                [
                    name,
                    len(y),
                    step,
                    op,
                    window if op in ("smooth", "derivative") else "",
                    order if op == "derivative" else "",
                    cutoff if op == "lowpass" else "",
                    scale if op == "interpolate" else "",
                    len(new),
                    error,
                    fraction,
                    tolerance,
                    "通过" if fraction <= tolerance else "差异",
                ]
            )

        for window in [7, 11, 21, 49]:
            trial("smooth", signals.local(y, window), window)
            for order in range(1, 6):
                trial("derivative", signals.local(y, window, order, step), window, order)
        trial("integral", signals.integral(y, step))
        trial("semiintegral", signals.semi(y, step))
        trial("semiderivative", signals.semi(y, step, True))
        for scale in (2, 4, 8):
            trial("interpolate", signals.interpolate(y, scale), scale=scale)
        for f in (0.08, 0.16, 0.32):
            trial("lowpass", signals.lowpass(y, step, f / step), cutoff=f / step)
        trial("fft", signals.spectrum(y))
    with output.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "样本",
                "输入点",
                "步长绝对值",
                "运算",
                "窗口",
                "阶数",
                "截止",
                "倍率",
                "对照点数",
                "最大绝对差",
                "最大绝对差/原厂最大绝对值",
                "相对判据",
                "对照",
            ]
        )
        w.writerows(log)
    bad = [r for r in log if r[-1] != "通过"]
    for op in sorted({r[3] for r in log}):
        rows = [r for r in log if r[3] == op]
        print(op, len(rows), sum(r[-1] != "通过" for r in rows), max(r[-3] for r in rows))
    print("total", len(log), "points", sum(r[8] for r in log), "failed", len(bad))
    for r in bad[:5]:
        print(r)
    return len(bad)


if __name__ == "__main__":
    sys.exit(int(bool(check(Path(sys.argv[1]), Path(sys.argv[2])))))
