"""Parse shared numeric setpoint tables without importing the waveform profile."""

import math


def steps(text, columns, limit):
    rows = []
    for part in str(text).strip().replace("，", ",").replace("：", ":").replace("\n", ",").split(","):
        try:
            values = [float(v) for v in part.split(":")]
            if len(values) != columns or not all(math.isfinite(v) for v in values):
                raise ValueError
        except ValueError:
            raise ValueError(f"第 {len(rows) + 1} 行需要 {columns} 个有效数字，请检查分步表") from None
        rows.append(values)
        if len(rows) > limit:
            raise ValueError(f"分步表最多允许 {limit} 行")
    return rows
