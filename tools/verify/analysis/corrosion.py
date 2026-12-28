"""Compare Tafel numerical paths with CHI 21.02. No OS or instrument calls."""

import csv
import struct
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP

from tools.verify.analysis.calibration import Reference as Numeric


class Reference(Numeric):
    def __init__(self, path):
        super().__init__(path)
        pe = pefile.PE(str(path), fast_load=True)
        em = self.em
        em.mem_map(0x434000, 0x5000)
        em.mem_write(0x434000, pe.get_memory_mapped_image()[0x34000:0x39000])
        for addr in [0, 0xE12000, 0x454000, 0x455000, 0xAA6000, 0xAAA000]:
            em.mem_map(addr, 4096)
        for addr, code in [
            (0xBA36B8, "c3"),
            (0xAAADCC, "c20800"),
            (0xAA6AE9, "b801000000c20400"),
            (0x454C60, "c3"),
            (0x455250, "c3"),
            (0x438000, "c20400"),
            (0xBA3D70, "d9ecdd442404d9f1c3"),
            (0xBA3CE0, "dd442404c3"),
        ]:
            em.mem_write(addr, bytes.fromhex(code))
        em.hook_add(UC_HOOK_CODE, self.arrays, None, 0x454C60, 0x454C60)
        em.hook_add(UC_HOOK_CODE, self.record, None, 0x437B90, 0x437B90)
        em.hook_add(UC_HOOK_CODE, self.report_error, None, 0x438000, 0x438000)
        em.hook_add(UC_HOOK_CODE, self.exp, None, 0xBA3CE0, 0xBA3CE0)

    def exp(self, em, addr, size, unused):
        ptr = em.reg_read(UC_X86_REG_ESP) + 4
        self.set(ptr, np.exp(struct.unpack("<d", em.mem_read(ptr, 8))[0]), "d")

    def report_error(self, em, addr, size, unused):
        self.error = self.read(em.reg_read(UC_X86_REG_ESP) + 4 - self.obj)

    def arrays(self, em, addr, size, unused):
        ptr = em.reg_read(UC_X86_REG_ECX)
        self.set(ptr + 0xAE8, self.x + 0x40000)
        self.set(ptr + 0xAEC, self.y + 0x40000)

    def record(self, em, addr, size, unused):
        args = struct.unpack("<ff", em.mem_read(em.reg_read(UC_X86_REG_ESP) + 4, 8))
        self.steps.append(args)

    def invoke(self, entry):
        self.em.reg_write(UC_X86_REG_ECX, self.obj)
        self.set(self.bp - 0x25FC, self.obj + 0x3000)
        try:
            self.set(self.bp - 0x2600, 0x437FFF)
            self.start(entry, 0x437FFF)
        except Exception as exc:
            raise RuntimeError(hex(self.em.reg_read(UC_X86_REG_EIP))) from exc

    def calculate(
        self,
        x,
        y,
        param,
        segment=0,
        span=0.06,
        fit=False,
        anode=None,
        cathode=None,
        material=None,
        eq=None,
    ):
        self.reset()
        self.steps = []
        self.error = 0
        assert len(x) == len(y) and 3 <= len(x) < 65536
        self.em.mem_write(self.x, np.asarray(x, "<f4").tobytes())
        self.em.mem_write(self.y, np.asarray(y, "<f4").tobytes())
        for off, value in [(0x98, segment), (0x1FC, self.x), (0x200, self.y), (0xE0, len(x))]:
            self.set(self.obj + off, value)
        for off, value in zip([0x104, 0x108, 0x114, 0xBC], (*param, span)):
            self.set(self.obj + off, value, "f")
        self.invoke(0x435640)
        if material:
            for off, value in zip([0xA0, 0xA4, 0xA8, 0xAC], material):
                self.set(self.obj + off, value, "f")
        for bounds, lo, hi, flag in [(anode, 0x84, 0x7C, 0xB4), (cathode, 0x88, 0x80, 0xB8)]:
            if bounds:
                self.set(self.obj + lo, bounds[0], "f")
                self.set(self.obj + hi, bounds[1], "f")
                self.set(self.obj + flag, 1)
        if eq is not None:
            self.set(self.obj + 0x78, eq, "f")
        if fit:
            self.invoke(0x436AA0)
        else:
            self.invoke(0x435A00)
        values = dict(
            zip(
                "eq rp ma mc icorr mil ang gram al ah cl ch".split(),
                [
                    self.read(k, "f")
                    for k in [0x78, 0x74, 0x124, 0x128, 0x94, 0xB0, 0x9C, 0xC8, 0x84, 0x7C, 0x88, 0x80]
                ],
            )
        )
        values.update(
            zip(
                "start end ia ja ic jc".split(),
                [self.read(k) for k in [0xD8, 0xDC, 0xF0, 0xF4, 0xF8, 0xFC]],
            )
        )
        return values


def synthetic():
    # Vary the voltage axis, kinetics, absolute current, window width and fixed side.
    rng = np.random.default_rng(6358)
    for i in range(240):
        step = [0.001, 0.002, 0.0005][i % 3]
        start, stop = (-0.4, 0.4) if i % 2 else (0.4, -0.4)
        x = np.round(np.arange(start, stop, np.sign(stop - start) * step), 6)
        center = rng.uniform(-0.145, 0.145)
        m, v = rng.uniform(4, 12, 2)
        y = (10 ** ((x - center) * m) - 10 ** ((center - x) * v)) * 10 ** rng.uniform(-9, -6)
        y *= 1 + rng.normal(size=len(y)) * 0.003
        span = rng.choice([0.04, 0.06, 0.08, 0.1])
        opt = dict(fit=i % 4 > 0, span=span)
        if i % 4 == 2:
            opt["anode"] = (center + 0.06, center + 0.12)
        if i % 4 == 3:
            opt["cathode"] = (center - 0.12, center - 0.06)
        yield x, y, (start, stop, step), opt
    for start, stop in [(-0.3, 0.3), (0.3, -0.3)]:
        for center in [-0.28, 0.28]:
            x = np.linspace(start, stop, 600, endpoint=False)
            y = (10 ** ((x - center) * 6) - 10 ** ((center - x) * 8)) * 1e-7
            yield x, y, (start, stop, 0.001), {}


def main(folder, path):
    from voltlab.analysis.corrosion import Tafel
    from voltlab.formats.chi_archive import unpack
    from voltlab.formats.dataio import channels

    ref = Reference(folder / "chi660e.exe")
    raw = (folder / "tafel1.bin").read_bytes()
    param = unpack(raw).p[[0, 1, 8]]
    _, x, y, _ = channels(raw)[0][1]
    material = (1.0, 7.86, 55.845, 2.0)
    records = []
    checks = 0

    def compare(tag, x, y, param, seg, options):
        nonlocal checks
        got = ref.calculate(x, y, param, seg, **options, material=material)
        start, end = got["start"], got["end"]
        assert not ref.error, (tag, ref.error)
        engine = Tafel(x[start:end], y[start:end], param[:2])
        result = engine.solve(**options, material=material)
        keys = [k for k in got if k in result]
        for k in keys:
            value = result[k] + (start if k in ("ia", "ja", "ic", "jc") else 0)
            assert got[k] == value, (tag, k, got[k], value, options)
            checks += 1
        native = ref.steps[:-2] if options.get("fit") else []
        assert [(hi, lo) for lo, hi in engine.steps] == native, (tag, engine.steps, native)
        records.append(
            [
                tag,
                seg + 1,
                options.get("span", 0.06),
                bool(options.get("fit")),
                len(native),
                len(keys),
                got["eq"],
                got["ma"],
                got["mc"],
                got["rp"] or "",
                got["icorr"],
                "OK",
            ]
        )

    for seg in (0, 1):
        for span in (0.06, 0.1):
            for fit in (False, True):
                compare("tafel1.bin", x, y, param, seg, dict(fit=fit, span=span))
    for i, (x, y, param, options) in enumerate(synthetic()):
        compare(f"sim-{i + 1}", x, y, param, 0, options)
    with path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.writer(f)
        writer.writerow(
            [
                "case",
                "segment",
                "width_V",
                "Fit",
                "Fit_steps",
                "values",
                "Eeq_V",
                "mA_dec/V",
                "mC_dec/V",
                "Rp_ohm",
                "Icorr_A",
                "exact",
            ]
        )
        writer.writerows(records)
    print(
        len(records),
        "cases,",
        checks,
        "values,",
        sum(row[4] for row in records),
        "Fit windows matched exactly",
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
