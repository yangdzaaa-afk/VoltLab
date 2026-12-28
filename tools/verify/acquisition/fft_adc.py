"""Differential FFT tests for two accepted 24-bit windows. No device interaction."""

from pathlib import Path
import csv
import sys
import numpy as np
import pefile
from unicorn.x86_const import UC_X86_REG_EIP, UC_X86_REG_ESP, UC_X86_REG_EBP, UC_X86_REG_FPCW

from voltlab.acquisition.decoders.adc import Receiver, single
from voltlab.acquisition.decoders.fft_adc import Window, target
from tools.verify.acquisition.adc import Numerical


class Frequency(Numerical):
    def __init__(self, exe):
        super().__init__(exe)
        im = pefile.PE(str(exe), fast_load=True).get_memory_mapped_image()
        em = self.em
        pages = {start for start, _, _ in em.mem_regions()}

        def copy(x, y):
            for page in range(x & ~4095, y, 4096):
                if page not in pages:
                    em.mem_map(page, 4096)
                    pages.add(page)
            em.mem_write(x, im[x - 0x400000 : y - 0x400000])

        for x, y in [
            (0x791E90, 0x792080),
            (0x7C9370, 0x7C9770),
            (0x793AA7, 0x793BB5),
            (0x7947A9, 0x794916),
            (0x7949FF, 0x79501E),
            (0x75C187, 0x75C270),
            (0x75C6F0, 0x75CBF1),
            (0x51C1F0, 0x51C27F),
            (0x588BE0, 0x588C1F),
            (0x45C300, 0x45C33F),
            (0xC72000, 0xC73000),
            (0xC2FE48, 0xC2FE50),
            (0xBA3850, 0xBA386C),
            (0xBA4000, 0xBA4010),
            (0xBA5000, 0xBA6000),
        ]:
            copy(x, y)
        # Elementary CRT functions using x87 primitives, return float on stack.
        for x, code in [
            (0xBA4004, "dd442404d9fac3"),
            (0xBA3EC0, "dd442404d9fec3"),
            (0xBA55E0, "dd442404d9ffc3"),
            (0xBA55C0, "dd442404dd44240cd9f3c3"),
        ]:
            em.mem_write(x, bytes.fromhex(code))

    def part(self, entry, stop):
        em = self.em
        em.reg_write(UC_X86_REG_ESP, self.bp - 0x2600)
        em.reg_write(UC_X86_REG_EBP, self.bp)
        em.reg_write(UC_X86_REG_FPCW, 0x37F)
        em.emu_start(entry, stop, count=20000000)
        assert em.reg_read(UC_X86_REG_EIP) == stop, hex(em.reg_read(UC_X86_REG_EIP))

    def run(self, s, raw):
        self.reset()
        self.raw = raw
        self.pos = 0
        ob, bp = self.obj, self.bp
        imp = s.method == "IMP"
        f, dt, div, sens, amp = s.settings[0]
        self.set(bp - (0x100 if imp else 0xEC), ob)
        self.set(bp - (0xC4 if imp else 0xC0), amp, "f")
        self.set(bp - 0x94, dt, "f")
        for off, val in [(0x1B88, s.n), (0x1B9C, div), (0x198C, self.x), (0x1990, self.y)]:
            self.set(ob + off, val)
        for off, val in [
            (0x162C, f),
            (0x15FC, dt),
            (0x18A0, s.full_scale),
            (0x1820, s.adc_zero),
            (0x1828, s.adc_gain),
            (0x18A4, s.second_scale),
            (0x1824, s.second_zero),
            (0x182C, s.second_gain),
            (0x1E5C, sens),
        ]:
            self.set(ob + off, val, "f")
        self.part(*((0x793AA7, 0x793BB5) if imp else (0x75C187, 0x75C270)))
        center = self.read(0x136C, "I")
        assert 0 < center < s.n - 1
        if imp:
            self.part(0x7947A9, 0x794916)
            self.part(0x7949FF, 0x79501E)
        else:
            self.part(0x75C6F0, 0x75CBF1)
        assert self.pos == len(raw), (self.pos, len(raw))

        def get(off):
            return self.read(bp - off - ob, "f")

        return (
            (get(0xC8 if imp else 0xC4), get(0x64)),
            (
                center,
                get(0x28 if imp else 0x24),
                get(0x60),
                get(0xA4 if imp else 0xA0),
                get(0xA0 if imp else 0x9C),
                get(0x54),
                get(0x94 if imp else 0x8C),
            ),
        )


def vector(values):
    a = np.rint(np.asarray(values)).astype("<u4")
    assert np.max(a) < 2**24
    return a.view(np.uint8).reshape(-1, 4)[:, :3].tobytes()


def cases():
    rng = np.random.default_rng(6703)
    for k in ("IMP", "IMPT", "IMPE"):
        for j in range(34):
            freq = (
                [
                    100,
                    800,
                    9500,
                    100000,
                    200000,
                    200001,
                    300000,
                    300001,
                    400000,
                    400001,
                    500000,
                    500001,
                    600000,
                    600001,
                    700000,
                    700001,
                    800000,
                    800001,
                    900000,
                    900001,
                    1000000,
                ][j]
                if j < 21
                else 10.0 ** rng.uniform(0.1, 6.0)
            )
            n = 2048 if j in (0, 2, 7, 19, 30) else (128 if j % 2 else 256)
            b = (11 if n != 2048 else 223) + 0.1
            dt = (b / n if j % 3 else 1 - b / n) / freq
            if k == "IMP" and j >= 30:
                dt = (1 + b / n) / freq
            center = target(k, n, freq, dt)[0]
            div = 149 + j
            sens = 0.03 if j % 2 else 1e-6
            amp = (1, 10.0, 100.0, 1000.0)[j % 4]
            span = 2.5 if j % 3 else 10.0
            settings = [(freq, dt, div, sens, amp)]
            s = Window(k, "fft24", 1, n, span, 0.0013, 1.001, 2.5, 0.00243, 1.005, settings)
            a = np.arange(n) * 2 * np.pi / n
            p = (center + (-1, 0, 1)[j % 3]) * a
            v = (center + (1, 0, -1)[j % 3]) * a
            i = -np.cos(p + rng.uniform(-3.14, 3.14)) * 17000 + rng.normal(0, 12, n)
            e = np.cos(v + rng.uniform(-3.14, 3.14)) * 10000 + rng.normal(0, 6, n)
            raw = vector((32768 + i) * div) + vector((32768 + e) * div)
            yield s, raw


def compare(exe, dest):
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    em = Frequency(exe)
    rows = []
    for s, raw in cases():
        rec = Receiver(s)
        assert not rec.feed(raw[: s.n * 3 + 1])
        p = rec.feed(raw[s.n * 3 + 1 :])[0]
        assert rec.close() == "payload"
        a = p.auxiliary
        ref, components = em.run(s, raw)
        expected = (a[5], *a[8:12], *a[13:15])
        assert expected[0] == components[0], (s, expected, components)
        err = abs(complex(*p.values) - complex(*ref)) / abs(complex(*ref))
        assert err < 1.0e-5 and np.allclose(expected, components, rtol=2.0e-5, atol=1.0e-10), (
            s,
            expected,
            components,
            err,
            p.values,
            ref,
        )
        rows.append(
            [
                s.method,
                s.n,
                a[0],
                a[1],
                *a[5:8],
                *a[12:14],
                *ref,
                *p.values,
                err,
                expected == components,
                p.values == ref,
            ]
        )
    with dest.open("w", encoding="utf-8-sig", newline="") as fp:
        cw = csv.writer(fp)
        cw.writerow(
            "method length frequency sample_rate center I_bin V_bin correction phase native_re native_im re im error same_spectrum same_z".split()
        )
        cw.writerows(rows)
    print(
        len(rows),
        "pairs",
        sum(r[1] for r in rows) * 2,
        "conversions",
        sum(r[-2] for r in rows),
        "exact spectra",
        sum(r[-1] for r in rows),
        "exact impedances",
        max(r[-3] for r in rows),
        "max relative error",
    )


if __name__ == "__main__":
    compare(Path(sys.argv[1]), Path(sys.argv[2]))
