"""Compare the actual import path against independent CHI File Conversion tables."""

import csv
import sys
from decimal import Decimal
from pathlib import Path

import numpy as np

from voltlab.formats.dataio import block, bundle


def columns(k, parts):
    ds = [d for _, d in parts]
    _, x, y, f = ds[0]
    if k == "SSF":
        return np.concatenate([np.column_stack(d[1:3]) for d in ds])
    if k in ("IMP", "IMPT", "IMPE"):
        u, z = (f, x - 1j * y) if k == "IMP" else (x, ds[1][2] + 1j * ds[2][2])
        return np.column_stack((u, z.real, z.imag, np.abs(z), np.angle(z, deg=True)))
    if k == "TAFEL":
        # CHI writes the derived logarithm after rounding to binary32.
        # This is a compatibility check only. Fits still use double precision.
        return np.column_stack((x, y, np.log10(abs(y)).astype(np.float32)))
    if k == "BE":
        ds = ds[::-1]
    if not all(np.array_equal(d[1], x) for d in ds):
        raise ValueError("各通道横轴不同")
    return np.column_stack([x] + [d[2] for d in ds])


def compare(path):
    k, _, _ = block(path.read_bytes())
    values = columns(k, bundle(path))
    lines = path.with_suffix(".txt").read_text(encoding="gb18030").splitlines()
    first = next(
        i
        for i, s in enumerate(lines)
        if s.lower().startswith(("potential/v,", "time/sec,", "time/s,", "freq/hz,"))
    )
    table = [[Decimal(t.strip()) for t in s.split(",")] for s in lines[first + 1 :] if s.strip()]
    reference = np.asarray(table, dtype=float)
    if (
        values.shape != reference.shape
        or not np.isfinite(values).all()
        or not np.isfinite(reference).all()
    ):
        raise ValueError(f"{path} 点数、列数或有效性异常")
    quantum = np.array([[10.0 ** t.as_tuple().exponent for t in row] for row in table])
    diff = abs(values - reference)
    errors = np.argwhere(diff > quantum * 0.5000001 + 1e-14)
    detail = ""
    if len(errors):
        i, j = errors[0]
        detail = f"行 {i + 1} 列 {j + 1} 读取 {values[i, j]:.10g} 原厂 {table[i][j]}"
    return [
        path.name,
        k,
        *values.shape,
        len(errors),
        detail,
        lines[first],
        ", ".join(f"{v:.5g}" for v in diff.max(axis=0)),
    ]


if __name__ == "__main__":
    rows = [compare(p) for p in sorted(Path(sys.argv[1]).glob("*.bin"))]
    if not rows:
        raise ValueError("没有样例")
    if len(sys.argv) > 2:
        with open(sys.argv[2], "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(
                [
                    "样例",
                    "方法",
                    "数据行",
                    "数值列",
                    "超出末位半单位的数值",
                    "首个差异",
                    "原厂列名",
                    "各列最大绝对差",
                ]
            )
            w.writerows(rows)
    for row in rows:
        if row[4]:
            print(*row[:6])
    print(
        len(rows),
        len({r[1] for r in rows}),
        sum(r[2] for r in rows),
        sum(r[2] * r[3] for r in rows),
        sum(r[4] for r in rows),
    )
    sys.exit(int(any(row[4] for row in rows)))
