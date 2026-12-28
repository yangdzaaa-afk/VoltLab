"""Development-only differential tests for a fixed offline CHI numerical routine.

python -m tools.verify.analysis.autopeak <directory containing chi660e.exe and samples> <csv-path>
The desktop application never imports this module. No original code is bundled.
"""

import csv
import hashlib
import struct
import sys
from pathlib import Path

import numpy as np
import pefile
from unicorn import UC_ARCH_X86, UC_MODE_32, Uc
from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EIP, UC_X86_REG_ESP, UC_X86_REG_FPCW

from tools.inspect_chi import EXPECTED
from voltlab.analysis.peaks.autopeak import detect
from voltlab.formats.dataio import bundle


class Reference:
    obj = 0x2000000
    buffers = obj + 0x10000
    stack = obj + 0x1F0000
    done = stack + 0x5000

    def __init__(self, exe):
        raw = exe.read_bytes()
        if hashlib.sha256(raw).hexdigest() != EXPECTED:
            raise ValueError("仅核对已检查的 21.02 文件")
        pe = pefile.PE(data=raw, fast_load=True)
        image = pe.get_memory_mapped_image()
        base = pe.OPTIONAL_HEADER.ImageBase
        em = self.em = Uc(UC_ARCH_X86, UC_MODE_32)
        em.mem_map(self.obj, 0x200000)
        for addr, size in [(0x457000, 0x4000), (0xC00000, 0x20000), (0xBA3000, 0x1000)]:
            em.mem_map(addr, size)
            em.mem_write(addr, image[addr - base : addr - base + size])
        # Runtime helpers only. Use the SSE integer conversion path and a
        # local fabs(float) for finite values. No OS, I/O, imports or UI.
        em.mem_map(0x1095000, 0x1000)
        em.mem_write(0x1095C70, struct.pack("<I", 1))
        em.mem_map(0x41D000, 0x1000)
        em.mem_write(0x41D500, bytes.fromhex("d9442404d9e1c3"))

    def read(self, offset, fmt="f"):
        return struct.unpack("<" + fmt, self.em.mem_read(self.obj + offset, 4))[0]

    def run(self, x, y, shape, span, step, sign, maximum=10.0, threshold=0.0, cathodic=True):
        if not 6 <= len(x) == len(y) <= 1500 or not np.isfinite([x, y]).all():
            raise ValueError("仅用于短数值测试")
        em = self.em
        em.mem_write(self.obj, bytes(0x10000))
        for i in range(6):
            addr = self.buffers + i * 0x30000
            em.mem_write(self.obj + 0xAE8 + i * 4, struct.pack("<I", addr))
            em.mem_write(addr, bytes(0x30000))
        for offset, v in [
            (0x198, maximum),
            (0x190, threshold),
            (0x194, span),
            (0x184, step),
            (0x17C, int(sign < 0)),
        ]:
            em.mem_write(self.obj + offset, struct.pack("<f", v))
        for offset, v in [
            (0x18, int(cathodic)),
            (0x64, int(sign < 0)),
            (0x60, {"diffusion": 1, "gaussian": 0, "sigmoid": 2}.get(shape, 0)),
        ]:
            em.mem_write(self.obj + offset, struct.pack("<I", v))
        for addr, src in [(self.buffers, x), (self.buffers + 0x30000, y)]:
            em.mem_write(addr, np.asarray(src, dtype="<f4").tobytes())
        em.mem_write(self.stack, struct.pack("<III", self.done, 0, len(x)))
        em.reg_write(UC_X86_REG_ECX, self.obj)
        em.reg_write(UC_X86_REG_ESP, self.stack)
        em.reg_write(UC_X86_REG_FPCW, 0x37F)
        em.emu_start(
            0x458890 if shape == "time" else 0x457600, self.done, timeout=6000000, count=15000000
        )
        if em.reg_read(UC_X86_REG_EIP) != self.done:
            raise RuntimeError("数值例程未正常返回")
        count = self.read(0x6C, "i")
        if not 0 <= count < 30:
            raise ValueError("峰数异常")
        offsets = [0x1F8, 0x2E8, 0x270, 0x3D8]
        if shape in ("gaussian", "time"):
            offsets.append(0x360)
        if shape == "sigmoid":
            offsets = [0x1F8, 0x2E8, 0x270, 0x5B8, 0x450, 0x900]
        return [[self.read(t + 4 * i) for t in offsets] for i in range(count)]


def generated(ref):
    rng = np.random.default_rng(91)
    for step in [0.0005, 0.001, 0.002, 0.004, 0.005, 0.01]:
        x = np.arange(0, 0.6, step)
        for j in range(3):
            y = 1e-5 * (
                0.04
                + 0.1 * x
                + np.exp(-(((x - 0.14) / 0.031) ** 2))
                + np.exp(-(((x - 0.41) / 0.04) ** 2))
                + rng.normal(0, j * 0.002, len(x))
            )
            for shape in ("gaussian", "diffusion"):
                for sign in (-1, 1):
                    ref_rows = ref.run(x, y * sign, shape, 0.24, step, sign)
                    expected = [r for r in ref_rows if r[2] != 0]
                    actual = detect(x, y * sign, 0.24, shape, "up" if sign > 0 else "down")
                    equal = len(expected) == len(actual)
                    for peak, (ep, eh, ip, area, *_) in zip(actual, expected):
                        if (
                            abs(ep - x[peak.apex]) > 1e-7
                            or abs(eh - x[peak.half]) > 1e-7
                            or abs(ip - peak.current) > 1e-11
                            or abs(area - peak.area) > 1e-12
                        ):
                            equal = False
                    yield [
                        step,
                        j * 0.002,
                        shape,
                        sign,
                        len(expected),
                        len(actual),
                        "通过" if equal else "差异",
                    ]


def wave_cases(ref, folder):
    rng = np.random.default_rng(417)
    for sample in ["npv1", "lsv1", "dpv1", "swv1", "cv1", "cv2"]:
        name, (_, x, y, _) = bundle(folder / (sample + ".bin"))[0]
        segments = 2 if name.technique == "CV" else 1
        for i, (vx, vy) in enumerate(zip(np.split(x, segments), np.split(y, segments)), 1):
            for span in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6):
                yield sample + "-" + str(i), vx, vy, 1 if vx[0] > vx[-1] else -1, span
    for step in [0.0005, 0.001, 0.002, 0.004, 0.005, 0.01]:
        t = np.arange(0, 0.66, step)
        for wave in (1, 2):
            for noise in (0, 0.0005, 0.002):
                for base in (0.1, -0.43):
                    curve = 1 / (1 + np.exp((0.2 - t) / 0.017))
                    if wave == 2:
                        curve += 0.75 / (1 + np.exp((0.48 - t) / 0.014))
                    y = 1e-5 * (base + 0.14 * t + curve + rng.normal(0, noise, len(t)))
                    for sign in (1, -1):
                        yield (
                            f"{wave}级波 噪声{noise} 基值{base}",
                            sign * (0.57 - t),
                            sign * y,
                            sign,
                            0.26,
                        )


def waves(ref, folder, dest):
    rows = []
    for label, x, y, sign, span in wave_cases(ref, folder):
        step = abs(x[1] - x[0])
        target = [r for r in ref.run(x, y, "sigmoid", span, step, sign) if r[2] != 0]
        actual = detect(x, y, span, "sigmoid", "up" if sign > 0 else "down", step)
        out = [[x[p.apex], x[p.quarter], p.current, p.base, x[p.left], x[p.right]] for p in actual]
        ok = len(out) == len(target)
        delta = []
        if ok and out:
            delta = np.max(abs(np.array(target) - np.array(out)), axis=0)
            ok = bool(np.all(delta <= [1e-7, 1e-7, 1e-11, 1e-11, 1e-7, 1e-7]))
        rows.append([label, step, sign, span, len(target), len(out), "通过" if ok else "差异", *delta])
    with dest.with_name(dest.stem + "-S形波.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "输入",
                "步长 V",
                "方向",
                "宽度 V",
                "原厂非零波数",
                "新版波数",
                "对照",
                "Ew 最大差 V",
                "四分之一波位置最大差 V",
                "iw 最大差 A",
                "前基线最大差 A",
                "前足最大差 V",
                "后足最大差 V",
            ]
        )
        w.writerows(rows)
    bad = [r for r in rows if r[6] != "通过"]
    print(
        "waves",
        len(rows),
        "cases with waves",
        sum(r[4] > 0 for r in rows),
        "count",
        sum(r[4] for r in rows),
        "mismatch",
        len(bad),
    )
    for row in bad[:6]:
        print(row)
    return len(bad)


def time_cases(folder):
    for sample in ["it1", "dpa1", "ddpa1"]:
        for name, (_, x, y, _) in bundle(folder / (sample + ".bin")):
            for sign in (1, -1):
                for lo, hi in [(0.1, 4), (0.5, 10.0), (1.0, 30.0)]:
                    yield str(name), x, y, sign, lo, hi, 0.0
    rng = np.random.default_rng(411)
    for step in [0.02, 0.05, 0.1, 0.2]:
        t = np.arange(0, 24, step)
        for noise in (0, 0.0005, 0.003):
            for base in (0, 0.03, -0.014):
                curve = np.exp(-(((t - 5) / 0.7) ** 2)) + 0.65 * np.exp(-(((t - 14) / 1.4) ** 2))
                y = 1e-5 * (0.1 + base * t + curve + rng.normal(0, noise, len(t)))
                for sign in (1, -1):
                    for lo, hi, threshold in [(0.1, 4.0, 0.0), (1.0, 8.0, 5e-6), (0.2, 12.0, 8e-6)]:
                        yield f"双峰 噪声{noise} 斜率{base}", t, sign * y, sign, lo, hi, threshold


def time_peaks(ref, folder, dest):
    from voltlab.analysis.peaks.autopeak import detect_time

    rows = []
    for label, x, y, sign, lo, hi, cut in time_cases(folder):
        step = (x[-1] - x[0]) / (len(x) - 1)
        target = [r for r in ref.run(x, y, "time", lo, step, sign, hi, cut) if r[2] != 0]
        actual = detect_time(x, y, lo, hi, cut, "up" if sign > 0 else "down")
        out = [[x[p.apex], x[p.half], p.current, p.area, abs(x[p.trailing] - x[p.half])] for p in actual]
        ok = len(out) == len(target)
        delta = []
        if ok and out:
            delta = np.max(abs(np.array(target) - np.array(out)), axis=0)
            ok = bool(np.all(delta <= [1e-5, 1e-5, 1e-11, 1e-11, 1e-5]))
        rows.append(
            [label, step, sign, lo, hi, cut, len(target), len(out), "通过" if ok else "差异", *delta]
        )
    with dest.with_name(dest.stem + "-时间峰.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "输入",
                "步长 s",
                "方向",
                "最小宽度 s",
                "最大宽度 s",
                "阈值 A",
                "原厂非零峰数",
                "新版峰数",
                "对照",
                "tp 最大差 s",
                "半高时间最大差 s",
                "ip 最大差 A",
                "电量最大差 C",
                "半高宽最大差 s",
            ]
        )
        w.writerows(rows)
    bad = [r for r in rows if r[8] != "通过"]
    print(
        "time",
        len(rows),
        "cases with peaks",
        sum(r[6] > 0 for r in rows),
        "count",
        sum(r[6] for r in rows),
        "mismatch",
        len(bad),
    )
    for row in bad[:6]:
        print(row)
    return len(bad)


def check(folder, dest):
    ref = Reference(folder / "chi660e.exe")
    rows = []
    files = ["cv" + str(i) for i in range(1, 7)]
    files += "lsv1 dpv1 dpv2 dnpv1 swv1 swv2 acv1 acv2 shacv1 shacv2".split()
    for file in files:
        n, (_, xx, yy, _) = bundle(folder / (file + ".bin"))[0]
        count = 2 if n.technique == "CV" else 1
        for s, (x, y) in enumerate(zip(np.split(xx, count), np.split(yy, count)), 1):
            step = abs(x[1] - x[0])
            default = "diffusion" if n.technique in ("CV", "LSV") else "gaussian"
            for shape in ("diffusion", "gaussian"):
                for width in (0.1, 0.2, 0.3, 0.4, 0.5, 0.6):
                    expected = ref.run(x, y, shape, width, step, 1 if x[0] > x[-1] else -1)
                    internal_count = len(expected)
                    # Both report branches skip ip == 0 before printing Ep.
                    expected = [row for row in expected if row[2] != 0.0]
                    actual = detect(x, y, width, shape, step=step)
                    vals = []
                    for p in actual:
                        nums = [x[p.apex], x[p.half], p.current, p.area]
                        if p.trailing is not None:
                            nums.append(abs(x[p.half] - x[p.trailing]))
                        vals.append(nums)
                    equal = len(vals) == len(expected)
                    diffs = []
                    if equal and vals:
                        diffs = np.max(abs(np.array(vals) - np.array(expected)), axis=0)
                        equal = all(diffs[[0, 1]] <= 1e-7) and diffs[2] <= 1e-11 and diffs[3] <= 1e-12
                        if len(diffs) > 4:
                            equal = equal and diffs[4] <= 1e-7
                    rows.append(
                        [
                            file,
                            s,
                            shape,
                            width,
                            "是" if width == 0.5 and shape == default else "",
                            internal_count,
                            len(expected),
                            len(vals),
                            "通过" if equal else "差异",
                            *[float(v) for v in diffs],
                        ]
                    )
    with dest.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "示例",
                "段",
                "峰形",
                "搜索宽度 V",
                "新版推荐组合",
                "内部候选数",
                "原厂非零峰数",
                "新版峰数",
                "对照",
                "Ep 最大差 V",
                "Eh 最大差 V",
                "ip 最大差 A",
                "面积最大差 V·A",
                "半高宽最大差 V",
            ]
        )
        w.writerows(rows)
    bad = [r for r in rows if r[8] != "通过"]
    print(
        "cases",
        len(rows),
        "with peaks",
        sum(r[6] > 0 for r in rows),
        "peaks",
        sum(r[6] for r in rows),
        "mismatch",
        len(bad),
    )
    for row in bad[:8]:
        print(row)
    synthetic = list(generated(ref))
    with dest.with_name(dest.stem + "-双峰.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["步长 V", "噪声标准差相对幅度", "峰形", "方向", "原厂非零峰数", "新版峰数", "对照"])
        w.writerows(synthetic)
    failures = sum(r[-1] != "通过" for r in synthetic)
    print("generated", len(synthetic), "peaks", sum(r[4] for r in synthetic), "mismatch", failures)
    return len(bad) + failures + waves(ref, folder, dest) + time_peaks(ref, folder, dest)


if __name__ == "__main__":
    sys.exit(int(bool(check(Path(sys.argv[1]), Path(sys.argv[2])))))
