"""Run only CHI 21.02 numeric calibration and peak-window loops in isolated memory."""

from voltlab.analysis.quantitation.calibration import single, fit_curve, inverse, pick_index
import csv
import struct
import sys
import pefile
import numpy as np
from pathlib import Path
from unicorn import UC_HOOK_CODE
from tools.verify.formats.archive import Archive
from unicorn.x86_const import UC_X86_REG_EBP, UC_X86_REG_ESP, UC_X86_REG_EIP, UC_X86_REG_FPCW


class Reference(Archive):
    def __init__(self, path):
        super().__init__(path)
        a = pefile.PE(str(path), fast_load=True).get_memory_mapped_image()
        for va, n in [
            (0x41B000, 0x2000),
            (0x459000, 0x2000),
            (0x80A000, 0x2000),
            (0x838000, 0x4000),
            (0x6FB000, 0x4000),
            (0x85B000, 0x2000),
            (0xBA4000, 4096),
        ]:
            self.em.mem_map(va, n)
            self.em.mem_write(va, a[va - 0x400000 : va - 0x400000 + n])
        self.em.mem_write(0xBA4004, bytes.fromhex("dd442404d9fac3"))

    def run(self, lo, hi):
        em = self.em
        em.reg_write(UC_X86_REG_EBP, self.bp)
        em.reg_write(UC_X86_REG_ESP, self.bp - 0x6000)
        em.reg_write(UC_X86_REG_FPCW, 0x37F)
        em.emu_start(lo, hi, count=250000)
        assert em.reg_read(UC_X86_REG_EIP) == hi

    def calculate(self, x, y, sa=False, unknown=0):
        self.reset()
        self.set(self.bp - 0xB18, self.obj)
        self.set(self.bp - 0x2C, self.x)
        self.set(self.bp - 0x28, self.y)
        self.set(self.obj + (0xE4 if sa else 0xF8), len(x))
        self.set(self.obj + 0xB4, unknown, "f")
        for i, (a, b) in enumerate(zip(x, y)):
            self.set(self.obj + (0x11C if sa else 0x130) + 4 * i, a, "f")
            self.set(self.obj + (0x144 if sa else 0x158) + 4 * i, b, "f")
        if sa:
            self.run(0x80B66A, 0x80B826)
            return tuple(self.read(i, "f") for i in (0xA8, 0x84, 0x88))
        self.run(0x41CE9A, 0x41CFCC)
        return tuple(self.read(i, "f") for i in (0xBC, 0x8C, 0x90, 0x98))

    def pick(self, x, y, low, high):
        self.reset()
        self.set(self.bp - 0x4CAC, self.obj)
        self.set(self.bp - 0xAC8, len(x))
        self.set(self.obj + 0x7C, low, "f")
        self.set(self.obj + 0x80, high, "f")
        for i, (e, j) in enumerate(zip(x, y)):
            self.set(self.bp - 0x93C + 4 * i, e, "f")
            self.set(self.bp - 0x8C4 + 4 * i, j, "f")
        self.run(0x83B487, 0x83B58E)
        return self.read(self.bp - self.obj - 0x4CA8, "f")

    def report_values(self, x, y, windows, slopes, offsets):
        self.reset()
        self.set(self.bp - 0x4CCC, self.obj)
        self.set(self.bp - 0xAE0, len(x))
        self.set(self.obj + 0x94, len(windows))
        for i, (e, j) in enumerate(zip(x, y)):
            self.set(self.bp - 0x954 + 4 * i, e, "f")
            self.set(self.bp - 0x8DC + 4 * i, j, "f")
        for i, ((low, high), m, b) in enumerate(zip(windows, slopes, offsets)):
            self.set(self.obj + 0xB4 + 8 * i, low, "f")
            self.set(self.obj + 0xB8 + 8 * i, high, "f")
            self.set(self.obj + 0x9C + 4 * i, m, "f")
            self.set(self.obj + 0x84 + 4 * i, b, "f")
        self.run(0x6FE41D, 0x6FE870)
        return [self.read(self.bp - self.obj - off, "f") for off in (0x4CC8, 0x10, 0xB58, 0x4C)]

    def records(self, content, method):
        entries = {
            "external": (0x41BE93, 0x41C16A, 0x55C, 0xF0, 100, 0x41CFF0),
            "addition": (0x80A6F3, 0x80A96A, 0x55C, 0xDC, 101, 0x80B850),
            "report": (0x6FBCD3, 0x6FBFB3, 0x358, 0x114, 102, 0x6FEEF0),
            "time": (0x838DC3, 0x838F4D, 0x358, 0xF0, 103, 0x83BB30),
            "xy": (0x85B162, 0x85B291, 0x1368, 0xB4, 0, 0x85C830),
        }
        lo, hi, off, key, sig, call = entries[method]
        self.reset()
        self.raw = content
        self.trace = []
        self.pos = 0
        self.set(self.bp - off, self.obj)
        self.set(self.obj + key, sig)
        if method == "xy":
            self.set(self.obj + 0x110, self.x)
            self.set(self.obj + 0x114, self.y)
        self.em.mem_write(call, bytes.fromhex("c20800"))
        handle = self.em.hook_add(UC_HOOK_CODE, self.copy, None, call, call)
        try:
            self.run(lo, hi)
        finally:
            self.em.hook_del(handle)
        return self.pos


def check_files(ref):
    from voltlab.formats.cal_file import pack

    for mode in ["external", "addition", "time", "report", "xy"]:
        o = dict(
            rows=[dict(x=i * 0.5, y=i * 2 + 1) for i in range(4)],
            method=mode,
            species=[dict(low=-0.125, high=0.25, slope=1.5, intercept=0.25, name="A")],
            absolute=mode == "report",
            policy="first",
            scale="reference",
            shape="gaussian",
            signal="raw",
            title="A",
        )
        raw = pack(o)
        length = ref.records(raw, mode)
        assert length == dict(external=148, addition=148, report=128, time=76, xy=40)[mode], (
            mode,
            length,
        )
        if mode in ("external", "addition"):
            assert ref.read(0x74, "f") == (0.5 if mode == "addition" else 0.0)
            assert ref.read(0x90 if mode == "addition" else 0xA0, "f") == 3.0
        if mode in ("time", "report"):
            assert ref.read(0x90 if mode == "time" else 0x9C, "f") == 1.5
            assert ref.read(0x80 if mode == "time" else 0xB8, "f") == 0.25
        if mode == "xy":
            assert ref.read(0xC0) == 4 and ref.read(ref.y - ref.obj + 12, "f") == 7.0
    print("5 numeric file readers passed")


def verify(path, report):
    ref = Reference(path)
    check_files(ref)
    rng = np.random.default_rng(660)
    cases = []
    for mode in ("external", "addition"):
        sa = mode == "addition"
        for n in range(2 if sa else 3, 6 if sa else 7):
            for k in range(75):
                x = single(np.arange(n) * 10.0 ** rng.uniform(-6, 3))
                y = single(
                    (np.arange(n) + rng.uniform(0.2, 3))
                    * 10.0 ** rng.uniform(-7, 1)
                    * (1 + rng.normal(0, 0.02, n))
                )
                unknown = float(y[-1] * 0.9)
                result = fit_curve(x, y, mode, "chi21")
                native = ref.calculate(x, y, sa, unknown)
                actual = (
                    result["m"],
                    result["r"],
                    result["value"] if sa else inverse(unknown, result["m"], result["b"], True),
                )
                if not sa:
                    actual = actual + (result["b"],)
                for j, (title, a, b) in enumerate(
                    zip(["斜率", "相关系数", "浓度", "截距"], native, actual)
                ):
                    err = abs(a - b) / max(1e-20, abs(a))
                    cases.append([mode, n, k + 1, title, a, b, err])
    for k in range(400):
        x = single(rng.uniform(-1, 1, 12))
        y = single(rng.normal(size=12))
        y[rng.integers(12)] = 0
        lo = float(x[rng.integers(12)])
        hi = float(x[rng.integers(12)])
        refout = ref.pick(x, y, lo, hi)
        j, n = pick_index(x, y, lo, hi)
        got = 0 if j is None else y[j]
        cases.append(["窗口", n, k + 1, "信号", refout, got, abs(refout - got)])
    for k in range(200):
        windows = [(i, i + 0.95) for i in range(4)]
        x = single(np.tile(np.arange(4), 3) + rng.uniform(0, 0.95, 12))
        y = single(rng.normal(size=12))
        m = single(rng.uniform(0.02, 30.0, 4))
        b = single(rng.uniform(-1, 1, 4))
        native = ref.report_values(x, y, windows, m, b)
        for i, (lo, hi) in enumerate(windows):
            j, _ = pick_index(x, y, lo, hi)
            got = single((abs(y[j]) - b[i]) / m[i])
            cases.append(["多组分", i + 1, k + 1, "浓度", native[i], got, abs(got - native[i])])
    with open(report, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["模式", "点数", "组号", "指标", "原厂值", "独立实现", "误差"])
        w.writerows(cases)
    print(len(cases), "mismatch", sum(1 for r in cases if r[-1]), max(cases, key=lambda r: r[-1]))
    assert all(r[-1] < 1e-5 for r in cases)


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
