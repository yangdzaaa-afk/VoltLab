"""Development-only comparison with CHI 21.02 offline data-processing routines."""

import csv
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

        self.em.mem_map(0x506000, 0x3000)
        self.em.mem_map(self.obj + 0x802000, 0x1000)
        self.em.mem_map(self.obj + 0x805000, 0x1000)
        for a, b in ((0x506806, 0x5069F0), (0x508B2F, 0x508C6A), (0x508C83, 0x508CF9)):
            self.em.mem_write(a, image[a - base : b - base])
        self.em.mem_map(0xBF9000, 0x1000)
        self.em.mem_write(0xBF9890, image[0xBF9890 - base : 0xBF9894 - base])
        self.em.mem_map(0x438000, 0x1000)
        self.em.mem_write(0x438200, image[0x438200 - base : 0x438240 - base])
        self.em.mem_write(0x45C2C0, image[0x45C2C0 - base : 0x45C300 - base])
        # Runtime log10 and exp only. Branches and bounds are in the PE.
        self.em.mem_write(0xBA3D70, bytes.fromhex("d9ecdd442404d9f1c3"))
        self.em.mem_write(0xBA3CE0, bytes.fromhex("dd442404c3"))
        self.em.hook_add(UC_HOOK_CODE, self._exp, None, 0xBA3CE0, 0xBA3CE0)

    @staticmethod
    def _exp(em, addr, size, unused):
        p = em.reg_read(UC_X86_REG_ESP) + 4
        v = struct.unpack("<d", em.mem_read(p, 8))[0]
        em.mem_write(p, struct.pack("<d", np.exp(v)))

    def pair(self, op, x, y, xx, yy):
        """Run only the 21.02 grid checks and arithmetic, before any MFC call."""
        if not 2 <= len(x) <= 16000 or not len(x) == len(y) == len(xx) == len(yy):
            raise ValueError("Synthetic pairs require 2–16000 matching samples")
        em, bp = self.em, self.stack
        x1, xout, y1, yout, x2, y2 = [self.buffers + i * 0x30000 for i in range(6)]
        for p, v in [(x1, x), (xout, x), (y1, y), (yout, y), (x2, xx), (y2, yy)]:
            em.mem_write(p, np.asarray(v, "<f4").tobytes())
        em.mem_write(self.obj + 0x805C90, struct.pack("<IIII", x1, xout, y1, yout))
        if op == "subtract":
            frame = {0x4528: self.obj, 0x3A8: len(x), 0x3F78: x2, 0x3F74: y2}
            start, reject, end = 0x506806, 0x5068D8, 0x5069F0
        elif op == "mean":
            frame = {0x41A4: self.obj, 0x20: len(x), 0x3BF8: x2, 0x3BF4: y2, 0x2C: 2}
            start, reject, end = 0x508B2F, 0x508BDD, 0x508C6A
        else:
            raise ValueError(op)
        for offset, value in frame.items():
            em.mem_write(bp - offset, struct.pack("<I", value))
        em.reg_write(UC_X86_REG_EBP, bp)
        em.reg_write(UC_X86_REG_ESP, bp - 0x5000)
        em.reg_write(UC_X86_REG_FPCW, 0x37F)
        hook = em.hook_add(UC_HOOK_CODE, lambda em, *_: em.emu_stop(), None, reject, reject)
        try:
            em.emu_start(start, end, timeout=1000000, count=2000000)
        finally:
            em.hook_del(hook)
        if em.reg_read(UC_X86_REG_EIP) == reject:
            return None
        if em.reg_read(UC_X86_REG_EIP) != end:
            raise RuntimeError("Incomplete 21.02 combination")
        if op == "mean":
            em.emu_start(0x508C83, 0x508CF9, timeout=1000000, count=2000000)
            if em.reg_read(UC_X86_REG_EIP) != 0x508CF9:
                raise RuntimeError("Incomplete mean division")
        return tuple(np.frombuffer(em.mem_read(p, len(x) * 4), "<f4").astype(float) for p in (xout, yout))

    def process(
        self,
        y,
        operation,
        step=0.01,
        points=9,
        order=1,
        cutoff=8,
        scale=2,
        *,
        component="abs",
        logarithmic=False,
        axis=0,
        technique=11,
        rate=1.0,
        period=0.0,
    ):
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
            **dict.fromkeys(("exp", "log10", "square", "sqrt", "reciprocal"), 0x456A40),
        }[operation]
        em = self.em
        em.mem_write(self.obj, bytes(0x10000))
        for i in range(6):
            addr = self.buffers + i * 0x30000
            em.mem_write(self.obj + 0xAE8 + i * 4, struct.pack("<I", addr))
            em.mem_write(addr, bytes(0x30000))
        for offset, v in [(0x184, step), (0x180, rate), (0x188, period), (0x1A0, cutoff)]:
            em.mem_write(self.obj + offset, struct.pack("<f", v))
        for offset, v in [
            (0x28, technique),
            (0x44, points),
            (0x48, points),
            (0x4C, order),
            (0x40, int(operation == "lowpass")),
            (0x50, int(operation == "semiintegral")),
            (0x54, axis),
            (0x58, int(logarithmic)),
            # IDs 0xCE/CF/D0 bind to +0x5C. The native numerical routine
            # returns Im for selector 1 and Re for 2; compare physical bins.
            (0x5C, {"abs": 0, "imag": 1, "real": 2}[component]),
            (0x30, len(y) if entry == 0x456A40 else 0),
        ]:
            em.mem_write(self.obj + offset, struct.pack("<I", v))
        pointer = self.buffers + 0x30000
        em.mem_write(pointer, np.asarray(y, dtype="<f4").tobytes())
        if entry == 0x456A40:
            method = ("exp", "log10", "square", "sqrt", "reciprocal").index(operation) + 4
            em.mem_write(self.stack, struct.pack("<II", self.done, method))
        else:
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


def check_menu(exe):
    """Exercise signed and zero-valued branches without samples from disk."""
    from voltlab.analysis import signals
    from voltlab.analysis.processing import _legacy_unary, combine, transform
    from voltlab.data import TraceName

    reference = Numeric(exe)
    n = 0
    for signal in (
        np.r_[-1.0, np.zeros(15)],
        np.r_[1e-39, np.zeros(7)],
        np.array([0.1, -0.2, 0.3, 1.2, 0.5, -0.6, 0.7, 0.8]),
        np.random.default_rng(8042).normal(size=97),
    ):
        for component in ("abs", "real", "imag"):
            for logarithmic in (False, True):
                expected = reference.process(
                    signal, "fft", component=component, logarithmic=logarithmic, axis=1
                )
                actual = signals.native_spectrum(signal, component, logarithmic=logarithmic)
                np.testing.assert_allclose(actual, expected, rtol=2e-6, atol=1e-43)
                raw = reference.em.mem_read(reference.buffers, len(expected) * 4)
                np.testing.assert_allclose(
                    np.frombuffer(raw, "<f4"),
                    np.arange(len(expected)) / (0.01 * len(expected)),
                    rtol=2e-6,
                )
                n += 1
    signal = np.sin(np.arange(13) * 0.11)
    for code, technique in enumerate(("CV", "LSV", "SCV")):
        name = TraceName("Synthetic")
        name.technique = technique
        if code == 2:
            name.metadata = {"阶梯周期 / s": 0.1, "扫描步长 / mV": 2}
        else:
            name.scan = 50.0
        curves = [(name, ("E", np.arange(len(signal)) * 0.002, signal, None))]
        for axis, units in enumerate(("index", "frequency", "native")):
            expected = reference.process(
                signal, "fft", step=0.002, axis=axis, technique=code, rate=0.05, period=0.1
            )
            raw = reference.em.mem_read(reference.buffers, len(expected) * 4)
            _, rows, _ = transform(curves, dict(transform="fft", spectrumView="full", spectrumAxis=units))
            np.testing.assert_allclose(rows[0][1], np.frombuffer(raw, "<f4"), rtol=2e-6)
            np.testing.assert_allclose(rows[0][2], expected, rtol=2e-6, atol=1e-43)
            n += 1
    values = np.array([-2e10, -72.0, -50.0, -0.08, 0.0, 0.03, 2.0, 50.0, 54.0, 2e10])
    for op in ("sqrt", "reciprocal", "log10", "exp", "square"):
        actual, _, _ = _legacy_unary(values, op, "Y")
        np.testing.assert_allclose(actual, reference.process(values, op), rtol=2e-7, atol=0)
        n += 1
    for op in ("subtract", "mean"):
        for direction in (-1, 1):
            x = direction * np.arange(8, dtype=float) / 16
            y = np.sin(x)
            yy = np.cos(x)
            for offset in (-2.25, -2, 0, 2, 2.25):
                xx = x + offset / 16
                expected = reference.pair(op, x, y, xx, yy)
                curves = [("A", ("E", x, y, None)), ("B", ("E", xx, yy, None))]
                try:
                    result = combine(curves, {"op": op, "grid": "chi"})
                except ValueError:
                    if expected is not None or abs(offset) <= 2:
                        raise
                else:
                    assert expected is not None and abs(offset) <= 2
                    np.testing.assert_array_equal(result[0][1][1:3], expected)
                n += 1
    return n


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
    if sys.argv[1] == "--menu":
        print("21.02 synthetic cases", check_menu(Path(sys.argv[2])))
    else:
        sys.exit(int(bool(check(Path(sys.argv[1]), Path(sys.argv[2])))))
