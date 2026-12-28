"""Isolated verification of the potential and abort comparison branches only."""

import csv
from pathlib import Path
import sys
import numpy as np
from voltlab.experiments.macro_import import cv_limits, parse_macro
from voltlab.experiments.thresholds import crosses
from tools.verify.formats.archive import Archive
import pefile
import struct


class Protocol(Archive):
    def __init__(self, exe):
        super().__init__(exe)
        image = pefile.PE(str(exe), fast_load=True).get_memory_mapped_image()
        self.em.mem_map(0x6D3000, 0x4000)
        self.em.mem_write(0x6D3000, image[0x2D3000:0x2D7000])

    def normal(self, tech, ei, eh, el, pn, ef=0):
        self.reset()
        self.set(self.bp - 0x54, self.obj)
        self.set(self.obj + 0xF0, tech)
        offsets = [0xFC, 0x104, 0x108, 0x118, 0x100]
        for off, val in zip(offsets, [ei, eh, el, pn, ef]):
            self.set(self.obj + off, val, "f")
        self.start(0x6D3B9B, 0x6D4551)
        return [self.read(k, "f") for k in offsets]


class Stop(Protocol):
    def __init__(self, exe):
        super().__init__(exe)
        image = pefile.PE(str(exe), fast_load=True).get_memory_mapped_image()
        self.em.mem_map(0x70C000, 0x1000)
        # Only map the comparisons, jump table and return sentinel.
        self.em.mem_write(0x70C866, image[0x30C866:0x30CA24])
        self.em.mem_write(0x70CB48, image[0x30CB48:0x30CB60])
        from unicorn import UC_HOOK_CODE

        self.em.hook_add(UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), None, 0x70CA24, 0x70CA24)
        self.em.hook_add(UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), None, 0x70CB35, 0x70CB35)

    def test(self, mode, v, threshold):
        from unicorn.x86_const import UC_X86_REG_EIP, UC_X86_REG_EBP, UC_X86_REG_ESP

        self.reset()
        self.set(self.bp - 0x20, self.obj)
        self.set(self.obj + 0x13AC, mode)
        self.set(self.obj + 0x1814, v, "f")
        self.set(self.bp + 8, v, "f")
        self.set(self.obj + 0x17F0 + 4 * (mode - 2), threshold, "f")
        self.em.reg_write(UC_X86_REG_EBP, self.bp)
        self.em.reg_write(UC_X86_REG_ESP, self.bp - 0x2600)
        self.em.emu_start(0x70C86E, 0x70CA24, count=150)
        ip = self.em.reg_read(UC_X86_REG_EIP)
        assert ip in (0x70CA24, 0x70CB35), hex(ip)
        return ip == 0x70CA24


def cases(t):
    yield ("CV", 0.062, 0.162, 0.162, "n")
    yield ("CV", 0.162, -1.238, 0.162, "p")
    yield ("CV", 0.144, -1.156, -1.156, "p")
    rng = np.random.default_rng(6621)
    for _ in range(200):
        a, b, c = rng.uniform(-2, 2, 3)
        for p in ("p", "n"):
            for start, high, low in [(a, b, c), (a, c, c), (a, a, c), (c, b, c)]:
                yield ("CV", start, high, low, p)


def reference(folder, dest):
    t = Stop(folder / "chi660e.exe")
    cases_all = []
    for k, ei, eh, el, pn in cases(t):
        expected = t.normal(0, ei, eh, el, int(pn == "p"))
        x, y, z, d = cv_limits(ei, eh, el, pn)
        actual = [x, y, z, int(d == "p")]
        np.testing.assert_allclose(actual, expected[:4], rtol=1e-7, atol=1e-7)
        cases_all.append([k, ei, eh, el, pn, *actual, "通过"])
    print(len(cases_all), "CV")
    count = 0
    for m, name in [(2, "above"), (3, "below"), (4, "charge")]:
        for limit in [0.0001, 0.25, 1.0, 965.0, 2000.0]:
            for ratio in [-2, -1, -0.99999, -0.5, 0, 0.5, 0.99999, 1, 2]:
                actual = bool(crosses([limit * ratio], limit, name)[0])
                expected = t.test(m, limit * ratio, limit)
                assert actual == expected
                cases_all.append(
                    [name, limit * ratio, limit, None, None, actual, None, None, None, "通过"]
                )
                count += 1
    print(count, "comparisons")
    with (dest / "宏参数与终止条件.csv").open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(
            [
                "类型",
                "初始电位或信号",
                "上限或阈值",
                "下限",
                "原方向",
                "起点或触发",
                "高限",
                "低限",
                "方向为正",
                "原厂对照",
            ]
        )
        w.writerows(cases_all)


def inspect_files(folder, dest):
    result = []
    for file in sorted(folder.rglob("*")):
        if (
            not file.is_file()
            or file.suffix.lower() not in (".mcr", ".txt")
            or file.stat().st_size > 100000
        ):
            continue
        raw = file.read_bytes()
        if not any(v.strip().lower() == b"run" for v in raw.splitlines()):
            continue
        # Zero offset for the structural check. The application always uses
        # the reference chosen by the operator, separate from the macro.
        report = parse_macro(raw, file.name, {"kind": "total", "offset": "0"})
        for e in report["runs"]:
            row = e["row"] or {}
            origin = row.get("macro", {})
            fields = row.get("fields", {})
            result.append(
                [
                    file.name,
                    report["sha256"][:10],
                    e["line"],
                    e["tech"],
                    e["name"],
                    ", ".join(s["kind"] for s in e["saves"]),
                    fields.get("ei"),
                    fields.get("eh"),
                    fields.get("el"),
                    fields.get("ef"),
                    fields.get("pn"),
                    fields.get("v") if "v" not in e["missing"] else None,
                    fields.get("charge"),
                    ",".join(e["missing"]),
                    " / ".join(e["notes"]),
                    e["error"],
                ]
            )
    print(len(result), "runs", sum(not row[-1] for row in result), "with technique and preview")
    with (dest / "随附宏逐次核查.csv").open("w", encoding="utf-8-sig", newline="") as fp:
        w = csv.writer(fp)
        w.writerow(
            [
                "文件",
                "摘要前缀",
                "run 行号",
                "方法",
                "记录名",
                "明确保存",
                "起始 V",
                "高限 V",
                "低限 V",
                "终止 V",
                "起扫",
                "已指定扫速 mV/s",
                "限值 C",
                "未给出且预览需补入",
                "整理过程",
                "缺失或错误",
            ]
        )
        w.writerows(result)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires assertions")
    src, dst = map(Path, sys.argv[1:3])
    reference(src / "chi660e", dst)
    inspect_files(src, dst)
