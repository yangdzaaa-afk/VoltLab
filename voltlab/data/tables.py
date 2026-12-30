"""Common numeric columns for inspection, delimited export and Excel."""

import csv
import io
import re

import numpy as np

RAW = {
    "E": ("E/V", "I/A"),
    "t": ("t/s", "I/A"),
    "Z": ("Re/Ω", "-Im/Ω"),
    "Q": ("t/s", "Δf/Hz"),
    "C": ("t/s", "Q/C"),
    "V": ("t/s", "E/V"),
    "U": ("t/s", "U/V"),
    "ZE": ("E/V", "Z/Ω"),
    "ZT": ("t/s", "Z/Ω"),
    "index": ("Point", "I/A"),
}


def literal(s):
    if not isinstance(s, str):
        return s
    s = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", s)
    if s.lstrip().startswith(("=", "+", "@", "-")) and s not in ("-Im/Ω",):
        return "'" + s
    return s


def columns(name, x, y, f, *, kind=None, labels=None):
    headers = list(RAW[kind] if kind is not None else labels)
    arrays = [x, y]
    if f is not None:
        headers.append("f/Hz")
        arrays.append(f)
    if kind is not None:
        for label, v in (getattr(name, "source", None) or {}).items():
            headers.append(label)
            arrays.append(v[: len(x)])
    if any(len(v) != len(x) for v in arrays):
        raise ValueError("列长度不一致，无法安全显示")
    return headers, arrays


def table_of(items, result=None):
    if result is None:
        return [
            (str(n), *columns(n, x, y, f, kind=k), getattr(n, "metadata", None) or {})
            for n, (k, x, y, f) in items
        ]
    labels, rows, _ = result
    return [(str(n), *columns(n, x, y, f, labels=labels), {}) for n, x, y, f in rows]


def choose(tables, index):
    if not tables or not 0 <= index < len(tables):
        raise ValueError("请选择有效的曲线")
    return tables[index]


def page(tables, index=0, start=0, size=100):
    title, headers, arrays, info = choose(tables, index)
    # The grid requests this payload again on every page. Raw readings
    # are already available in the numeric columns and the verified VLT.
    if isinstance(info.get("WE1 原始记录"), dict):
        info = {k: v for k, v in info.items() if k != "WE1 原始记录"}
    n = len(arrays[0])
    if not 1 <= size <= 500:
        raise ValueError("请每次读取 1 至 500 个点")
    start = max(0, min(start, n - 1))
    data = np.column_stack([v[start : start + size] for v in arrays])
    if not np.isfinite(data).all():
        raise ValueError("表格中含有无效数字")
    return dict(
        options=[t[0] for t in tables],
        name=title,
        headers=headers,
        total=n,
        start=start,
        rows=data.tolist(),
        meta=info,
    )


def delimited(table, sep=","):
    title, headers, arrays, info = table
    result = io.StringIO(newline="")
    writer = csv.writer(result, delimiter=sep, lineterminator="\r\n")
    writer.writerow([literal(key) for key in headers])
    for row in zip(*arrays):
        writer.writerow([repr(float(v)) for v in row])
    return result.getvalue().encode("utf-8-sig")
