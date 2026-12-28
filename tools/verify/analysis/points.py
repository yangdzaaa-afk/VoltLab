"""Compare only CHI 21.02's point selection and linear coordinate arithmetic in isolation."""

import argparse
import struct
from pathlib import Path

import numpy as np
import pefile
from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_EIP, UC_X86_REG_ESP, UC_X86_REG_FPCW

from tools.verify.analysis.autopeak import Reference as NumericReference
from voltlab.analysis.points import keep_slice, moved, nearest


class Reference(NumericReference):
    doc = 0x3000000
    bp = NumericReference.stack - 0x1000

    def __init__(self, exe):
        super().__init__(exe)
        pe = pefile.PE(str(exe), fast_load=True)
        base = pe.OPTIONAL_HEADER.ImageBase
        image = pe.get_memory_mapped_image()
        for address, size in ((0x529000, 0x2000), (0x531000, 0x1000), (0x504000, 0x2000)):
            self.em.mem_map(address, size)
            self.em.mem_write(address, image[address - base : address - base + size])
        self.em.mem_map(self.doc + 0x800000, 0x6000)
        for address in (0x527000, 0x544000):
            self.em.mem_map(address, 0x1000)
        # Replace view lookups with constant axis-direction decisions.
        self.em.mem_write(0x544B50, bytes.fromhex("31c0c3"))
        self.em.mem_write(0x5276C0, bytes.fromhex("31c0c20400"))
        self.em.mem_write(0x5279D0, b"\xa1" + struct.pack("<I", self.obj + 0x60) + b"\xc2\x04\x00")
        self.put(self.doc + 0x805C94, self.buffers)
        self.put(self.doc + 0x805C9C, self.buffers + 0x10000)
        self.put(self.obj + 0x108, 0)
        self.put(self.obj + 0x10C, 750)
        self.put(self.obj + 0x170, -1.0, "f")
        self.put(self.obj + 0x174, 1.0, "f")

    def put(self, addr, value, fmt="i"):
        self.em.mem_write(addr, struct.pack("<" + fmt, value))

    def calculate(self, start, stop):
        self.em.reg_write(UC_X86_REG_EBP, self.bp)
        self.em.reg_write(UC_X86_REG_ESP, self.bp - 0x4000)
        self.em.reg_write(UC_X86_REG_FPCW, 0x37F)
        self.em.emu_start(start, stop, count=90000)
        if self.em.reg_read(UC_X86_REG_EIP) != stop:
            raise RuntimeError("数值片段没有到达预期边界")

    def pick(self, x, target):
        if not 2 <= len(x) <= 1500 or not min(x) < target < max(x):
            raise ValueError("只核对单调段内部的点")
        self.put(self.bp - 0x158, self.obj)
        self.put(self.bp - 0x24, self.doc)
        self.put(self.doc + 0x800A2C, 0)
        self.put(self.doc + 0x800A30, len(x))
        self.put(self.bp - 0x2C, target, "f")
        self.em.mem_write(self.buffers, np.asarray(x, dtype="<f4").tobytes())
        self.calculate(0x529A8A, 0x529BDE)
        return self.read(0x124, "i")

    def remove(self, x, y, left, right, eligible):
        """Single-channel working copies and the original dialog's count guard only."""
        if not 4 <= len(x) == len(y) <= 1500 or min(left, right) < 0 or left + right == 0:
            raise ValueError("首尾点数无效")
        self.put(self.bp - 0xA4, self.doc)
        self.put(self.bp - 0x24, left)
        self.put(self.bp - 0x20, right)
        self.put(self.doc + 0x800A18, len(x))
        self.put(self.doc + 0x800868, 0)
        self.put(self.doc + 0x80251C, 0)
        self.em.mem_write(self.buffers, np.asarray(x, dtype="<f4").tobytes())
        self.em.mem_write(self.buffers + 0x10000, np.asarray(y, dtype="<f4").tobytes())
        self.calculate(0x504BAF, 0x5052BB if eligible else 0x504BCA)
        if not eligible:
            return
        n = struct.unpack("<i", self.em.mem_read(self.doc + 0x800A18, 4))[0]
        if not 1 <= n <= len(x):
            raise ValueError("无效输出长度")
        return [
            np.frombuffer(self.em.mem_read(self.buffers + offset, n * 4), "<f4")
            for offset in (0, 0x10000)
        ]

    def drag(self, value, lower, upper, height, delta, upward):
        if not lower <= value <= upper or not 1 <= height <= 2000 or abs(delta) > 4000:
            raise ValueError("超出受测范围")
        self.put(self.bp - 0x450, self.obj)
        self.put(self.bp - 0x28, self.doc)
        self.put(self.obj + 0x60, int(upward))
        self.put(self.obj + 0x124, 0)
        self.put(self.buffers, 0.0, "f")
        self.put(self.buffers + 0x10000, value, "f")
        self.put(self.obj + 0x178, lower, "f")
        self.put(self.obj + 0x17C, upper, "f")
        self.put(self.obj + 0x110, 20)
        self.put(self.obj + 0x114, 20 + height)
        self.put(self.obj + 0x98, 200)
        self.put(self.bp + 0x10, 200 + delta)
        self.calculate(0x52AD42, 0x52AE1D)
        self.calculate(0x52AE46, 0x52AE76)
        return self.read(self.buffers + 0x10000 - self.obj)


def verify_samples(ref, folder):
    from voltlab.analysis.processing import slices
    from voltlab.formats.dataio import bundle

    files = channels = crops = selected = edited = 0
    for path in sorted(folder.glob("*.bin")):
        files += 1
        for name, (kind, x, y, _) in bundle(path):
            if kind == "Z":
                continue
            channels += 1
            for start in range(0, len(x) - 3, 1200):
                a, b = (np.asarray(z[start : start + 1200], dtype="<f4") for z in (x, y))
                left, right = min(len(a) // 10, 12), 1
                cut = keep_slice(len(a), left, right, True)
                xo, yo = ref.remove(a, b, left, right, True)
                np.testing.assert_array_equal(a[cut], xo)
                np.testing.assert_array_equal(b[cut], yo)
                crops += 1
            for part in slices(name, kind, x):
                a, b = (np.asarray(z[part][:1200], dtype="<f4") for z in (x, y))
                if len(a) < 4 or not (np.all(np.diff(a) > 0) or np.all(np.diff(a) < 0)):
                    continue
                lo, hi = float(b.min()), float(b.max())
                for j in sorted({1, len(a) // 3, len(a) // 2, len(a) - 2}):
                    target = float(a[j])
                    orig = ref.pick(a, target)
                    if orig != nearest(a, target):
                        raise AssertionError((path.name, kind, j, orig))
                    selected += 1
                    if lo < hi:
                        for up in (True, False):
                            val = float(b[j])
                            orig = ref.drag(val, lo, hi, 383, 57, up)
                            new = float(np.float32(moved(val, lo, hi, 383, 57, up)))
                            if orig != new:
                                raise AssertionError((path.name, kind, j, up, val, lo, hi, orig, new))
                            edited += 1
    if not files or not selected or not crops:
        raise ValueError("未找到可用于选点和裁剪的 BIN 样例")
    print(
        f"读取 {files} 份 BIN，{channels} 条非复阻抗信号，核对 {crops} 次分块裁剪、{selected} 次选点、{edited} 次拖动，全部一致"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exe", type=Path)
    parser.add_argument("--samples", type=Path, help="可选的原厂 BIN 目录")
    args = parser.parse_args()
    ref = Reference(args.exe)
    rng = np.random.default_rng(660)
    picks = edits = 0
    for direction in (-1, 1):
        for i in range(120):
            x = np.sort(rng.uniform(-0.75, 0.75, 128)).astype(np.float32)[::direction]
            target = np.float32(rng.uniform(-0.5, 0.5))
            if i % 3 == 0:
                x = np.arange(64, dtype=np.float32)[::direction]
                target = np.float32(rng.integers(1, 61) + 0.5)
            elif i % 3 == 1:
                target = x[65]
            expected = ref.pick(x, target)
            actual = nearest(x, float(target))
            if expected != actual:
                raise AssertionError((i, direction, target, expected, actual))
            picks += 1
    for upward in (False, True):
        for exponent in (-10, -6, -3, 0, 3):
            for _ in range(80):
                lower, value, upper = map(
                    float, np.asarray([-2.5, rng.uniform(-2.4, 3.9), 4.0]) * 10.0**exponent
                )
                lower, value, upper = map(float, np.asarray([lower, value, upper], dtype=np.float32))
                height = int(rng.integers(140, 1300))
                delta = int(rng.integers(-height * 2, height * 2)) or 1
                expected = ref.drag(value, lower, upper, height, delta, upward)
                actual = float(np.float32(moved(value, lower, upper, height, delta, upward)))
                if expected != actual:
                    raise AssertionError((value, lower, upper, height, delta, upward, expected, actual))
                edits += 1
    trimmed = skipped = 0
    for size in (5, 6, 9, 10, 15, 20, 99, 250, 601, 1200):
        x, y = rng.normal(size=(2, size)).astype(np.float32)
        for total in dict.fromkeys([1, size // 2 - 1, size // 2, size // 2 + 1]):
            for left in dict.fromkeys((0, total // 2, total)):
                right = total - left
                try:
                    sl = keep_slice(size, left, right, compatible=True)
                except ValueError:
                    ref.remove(x, y, left, right, False)
                    skipped += 1
                else:
                    a, b = ref.remove(x, y, left, right, True)
                    np.testing.assert_array_equal(x[sl], a)
                    np.testing.assert_array_equal(y[sl], b)
                    trimmed += 1
    print(f"核对 {picks} 次选点、{edits} 次拖动、{trimmed} 次裁剪和 {skipped} 次超限，全部一致")

    if args.samples:
        verify_samples(ref, args.samples)


if __name__ == "__main__":
    main()
