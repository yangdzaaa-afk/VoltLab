"""Compare integer element positions and movement in isolated CHI 21.02 layout arithmetic.

Only synthetic networks and the exact executable checked by Elements are used.
Stop before wire drawing, window refreshes, or any external call.
"""

import csv
import struct
import sys
from copy import deepcopy
from pathlib import Path

import numpy as np
import pefile
from unicorn.x86_const import (
    UC_X86_REG_ECX,
)

from tools.verify.analysis.impedance import Elements
from voltlab.analysis.impedance.layout import move, position, ranked
from voltlab.analysis.impedance.model import PRESETS, preset
from voltlab.formats.imp_file import pack


class Positions(Elements):
    def __init__(self, exe):
        super().__init__(exe)
        im = pefile.PE(str(exe), fast_load=True).get_memory_mapped_image()
        self.em.mem_map(0x56B000, 0x3000)
        self.em.mem_write(0x56B000, im[0x16B000:0x16E000])
        self.em.mem_write(0xBA5BFC, im[0x7A5BFC:0x7A5C0C])

    def points(self, n):
        return [struct.unpack("<ii", self.em.mem_read(self.x + i * 276 + 16, 8)) for i in range(3, n + 1)]

    def rank(self, model, rr):
        n = self.populate(pack(model))
        self.set(self.obj + 0x270, rr)
        self.em.reg_write(UC_X86_REG_ECX, self.obj)
        self.start(0x56B650, 0x56BEA0)
        return self.points(n)

    def translate(self, points, which):
        n = len(points) + 2
        assert 3 <= n <= 20 and which in (1, 2, 3, 4)
        for i, pair in enumerate(points, 3):
            self.em.mem_write(self.x + i * 276 + 16, struct.pack("<ii", *pair))
        self.set(self.obj + 0x244, n)
        self.set(self.obj + 0x274, which)
        self.set(self.bp - 0xD8, self.obj)
        # Bounds and offsets. All scratch points are overwritten before use.
        self.start(0x56DD6F, 0x56DDA5)
        self.start(0x56DDFE, 0x56E0D3)
        blocked = bool(struct.unpack("<i", self.em.mem_read(self.bp - 0xCC, 4))[0])
        if blocked:
            # Restore the entire group without invoking the window refresh.
            self.start(0x56E0EB, 0x56E166)
        return self.points(n), not blocked


def schema(links):
    model = preset("one")
    element = model["elements"][0]
    model["elements"] = [
        dict(deepcopy(element), name=f"R{i + 1}", a=a, b=b) for i, (a, b) in enumerate(links)
    ]
    return model


def blocks(*series):
    return schema(
        [(j + 1, j + 2 if j != len(series) - 1 else 0) for j, n in enumerate(series) for i in range(n)]
    )


def cases():
    return [preset(k) for k in PRESETS] + [
        blocks(1, 1, 1),
        blocks(2),
        blocks(3),
        blocks(1, 3),
        blocks(1, 4),
        blocks(2, 2, 1),
        blocks(1, 2, 1),
        blocks(1, 2, 2, 2),
        blocks(1, 2, 2, 2, 2),
        blocks(1, 3, 3),
        schema([(1, 2), (2, 3), (3, 0), (2, 0)]),
        schema([(1, 2), (2, 0), (2, 3), (3, 0)]),
        schema([(1, 2), (2, 3), (3, 0), (2, 4), (4, 0), (2, 0)]),
        schema([(1, 2), (2, 3), (3, 0), (2, 4), (4, 0), (4, 3)]),
        schema([(1, 2), (2, 3), (3, 0), (1, 0)]),
        schema([(1, 2), (2, 0), (1, 3), (3, 0), (2, 3)]),
    ]


def series_cases(count=250):
    rng = np.random.default_rng(786)
    for k in range(count):
        links = [(1, 0)]
        next_id = 2
        for _ in range(int(rng.integers(1, 13))):
            i = int(rng.integers(0, len(links)))
            a, b = links[i]
            if rng.random() < 0.53:
                links[i : i + 1] = [(a, next_id), (next_id, b)]
                next_id += 1
            else:
                links.insert(i + 1, (a, b))
        yield schema(links)


def verify(exe, report):
    r = Positions(exe)
    data = []
    adapted = 0
    for case, model in enumerate([*cases(), *series_cases()], 1):
        for mode in range(1, 5):
            expected = r.rank(model, mode)
            calculated = ranked(model["elements"], mode)
            assert calculated == [list(p) for p in expected], (case, mode, expected, calculated)
            shown = position(model, mode)
            adapted += int(shown["adapted"])
            for i, (a, b, c) in enumerate(zip(expected, calculated, shown["positions"], strict=True), 1):
                data.append(["排列", case, mode, i, *a, *b, *c])
    print(len(data), "ranked positions", adapted, "diagrams adjusted to fit", flush=True)
    rng = np.random.default_rng(711)
    cases_moved = 0
    for j in range(300):
        count = int(rng.integers(1, 19))
        low, high = ([2000, 2000], [7501, 8501]) if j % 2 else ([0, 0], [10001, 10001])
        p = rng.integers(low, high, (count, 2)).tolist()
        for v, name in enumerate(("right", "left", "down", "up"), 1):
            expected, success = r.translate(p, v)
            calculated, ok = move(p, name)
            assert success == ok and calculated == [list(x) for x in expected], (j, name)
            cases_moved += int(ok)
            for i, (a, b) in enumerate(zip(expected, calculated, strict=True), 1):
                data.append([name, j + 1, int(ok), i, *a, *b, *b])
    with report.open("x", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(
            [
                "操作",
                "电路序号",
                "模式或移动成功",
                "元件序号",
                "原厂 X",
                "原厂 Y",
                "计算 X",
                "计算 Y",
                "可视 X",
                "可视 Y",
            ]
        )
        w.writerows(data)
    print(
        "1200 translation cases",
        cases_moved,
        "accepted",
        1200 - cases_moved,
        "rolled back",
        len(data),
        "total positions",
    )


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
