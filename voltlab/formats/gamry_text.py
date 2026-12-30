"""Gamry Framework IVT tables and explicit-unit Vf/Im exports.

Read the measured columns, not setpoints, assumed reference offsets or density.
The source data retain their recorded order, including repeated coordinates.
"""

import csv
import hashlib
import re

import numpy as np

from voltlab.data import TraceName
from voltlab.formats.chi_text import CURRENT, TIME, VOLT, norm

TABLE_TAG = re.compile(r"(?:OCV)?CURVE\d*\Z", re.I)
DECIMAL_COMMA = re.compile(r"[+-]?(?:\d+,\d+|,\d+)(?:[eE][+-]?\d+)?\Z")
IMPEDANCE = {"freq", "frequency", "zreal", "zimag", "zmod", "zphz", "zre", "zim"}
MAX_COLUMNS = 128
PROBE = 256 * 1024


def _cells(line, delimiter):
    fields = [v.strip() for v in next(csv.reader([line], delimiter=delimiter, strict=True))]
    # Framework indents all table headings and rows by one leading tab.
    if delimiter == "\t" and fields and not fields[0]:
        fields.pop(0)
    while fields and not fields[-1]:
        fields.pop()
    return fields


def _number(value, separator):
    if separator != "," and DECIMAL_COMMA.fullmatch(value):
        value = value.replace(",", ".")
    return float(value)


def _decode(raw):
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeError:
        # Framework historically uses local Windows encodings; ASCII table
        # fields remain the same, while CP1252 handles legacy micro symbols.
        return raw.decode("cp1252")


def _fields(header):
    fields = []
    for cell in header:
        match = re.fullmatch(r"([a-z][a-z0-9]*)(?:/(.+)|\((.+)\)|\[(.+)\])", norm(cell))
        if match:
            fields.append((match[1], next(v for v in match.groups()[1:] if v is not None)))
        else:
            fields.append((norm(cell), ""))
    return fields


def _columns(names, units):
    """Resolve explicit supported measured axes; never derive density or setpoint."""
    keys = [norm(n) for n in names]
    if any(n in IMPEDANCE for n in keys):
        raise ValueError("Gamry 阻抗表暂不支持，请导出明确频率及实、虚部的通用数据表")
    if len(names) > MAX_COLUMNS or len(set(keys)) != len(keys) or any(not n for n in keys):
        raise ValueError("Gamry 表头为空、重复或列数异常")
    selected = {}
    for i, (key, unit) in enumerate(zip(keys, map(norm, units), strict=True)):
        if key == "vf":
            # Gamry's published Overloads example uses V vs. Ref. while its
            # IVT API documents V. Neither uniquely identifies a reference.
            if unit in ("vvs.ref.", "vvs.ref", "vvsref.", "vvsref"):
                unit = "v"
            options = VOLT
        elif key == "im":
            options = CURRENT
        elif key == "t":
            options = TIME
        else:
            continue
        if unit not in options:
            raise ValueError(f"Gamry {names[i]} 单位不明确或不支持：{units[i] or '缺失'}")
        selected[key] = (i, options[unit])
    if len(selected) < 2 or not {"vf", "im"} & selected.keys():
        raise ValueError("Gamry 表中缺少带单位的时间、电位或绝对电流")
    return selected


def _values(rows, names, units, separator, *, start):
    arrays = [[] for _ in names]
    for i, row in enumerate(rows, start):
        try:
            cells = _cells(row, separator)
            if len(cells) != len(names):
                raise ValueError
            for j, cell in enumerate(cells):
                if norm(names[j]) == "over" and norm(units[j]) == "bits":
                    # The location of a non-period is the documented flag,
                    # not its character. Legacy firmware may emit fewer bits.
                    if not re.fullmatch(r"[.A-Za-z]{1,13}", cell):
                        raise ValueError
                    arrays[j].append(sum(1 << k for k, c in enumerate(cell) if c != "."))
                else:
                    arrays[j].append(_number(cell, separator))
        except (ValueError, OverflowError, csv.Error) as exc:
            raise ValueError(f"Gamry 数据第 {i} 行无效，应包含 {len(names)} 列") from exc
    if not arrays or len(arrays[0]) < 2:
        raise ValueError("Gamry 数据有效点不足")
    a = np.asarray(arrays, dtype=float)
    if not np.isfinite(a).all():
        raise ValueError("Gamry 数据存在非有限数值")
    return a


def _tables(lines):
    """Yield supported raw IVT curve tables in their original file order."""
    found = False
    i = 0
    while i < len(lines):
        fields = [v.strip() for v in lines[i].split("\t")]
        i += 1
        if len(fields) < 2:
            continue
        if fields[1].upper() == "TABLE":
            tag = fields[0]
        elif fields[0].upper() == "TABLE":
            tag = fields[1]
        else:
            continue
        if tag.upper().startswith("ZCURVE"):
            raise ValueError("Gamry ZCURVE 阻抗表暂不支持，请导出通用阻抗数据")
        if not TABLE_TAG.fullmatch(tag):
            continue
        found = True
        try:
            size = int(fields[2])
            if size < 2 or i + 2 + size > len(lines):
                raise ValueError
            names = _cells(lines[i], "\t")
            units = _cells(lines[i + 1], "\t")
            if len(names) != len(units):
                raise ValueError
        except (ValueError, IndexError, csv.Error) as exc:
            raise ValueError(f"Gamry {tag} 点数或表头不完整") from exc
        axes = _columns(names, units)
        a = _values(lines[i + 2 : i + 2 + size], names, units, "\t", start=i + 3)
        i += size + 2
        # Do not silently discard additional numeric rows beyond the count.
        if i < len(lines):
            following = lines[i].lstrip("\t ").split("\t", 1)[0].strip()
            if re.fullmatch(r"\d+", following):
                raise ValueError(f"Gamry {tag} 实际点数超过表中声明")
        yield tag, names, units, axes, a
    if not found:
        raise ValueError("未找到可读取的 Gamry IVT 曲线表（CURVE / OCVCURVE）")


def _export(lines):
    """Recognize a flat, explicit-unit CSV/TXT table, without guessing headers."""
    for i, line in enumerate(lines[:2000]):
        if not line.strip():
            continue
        for separator in ("\t", ";", ","):
            if separator not in line:
                continue
            try:
                header = _cells(line, separator)
            except csv.Error:
                continue
            if len(header) < 2:
                continue
            fields = _fields(header)
            names, units = zip(*fields, strict=True)
            if len({"t", "vf", "im"} & set(names)) < 2:
                continue
            if "vf" not in names and not {"t", "im"} <= set(names):
                continue
            if any(n in IMPEDANCE for n in names):
                return
            # Also accept a pasted raw table's second, explicit unit row.
            if not any(units) and i + 1 < len(lines):
                possible = _cells(lines[i + 1], separator)
                if len(possible) == len(names) and any(
                    norm(v) in (VOLT | CURRENT | TIME) for v in possible
                ):
                    units = possible
                    i += 1
            axes = _columns(names, units)
            # Use readable keys in the provenance and keep each physical unit.
            a = _values(
                [line for line in lines[i + 1 :] if line.strip()], names, units, separator, start=i + 2
            )
            yield "", names, units, axes, a
            return


def _curves(path, tables, raw, native):
    digest = hashlib.sha256(raw).hexdigest()
    out = []
    for tag, names, units, axes, a in tables:
        t, v, c = (axes.get(k) for k in ("t", "vf", "im"))
        pairs = []
        if v is not None and c is not None:
            pairs.append(("E", v, c))
        if t is not None and c is not None:
            pairs.append(("t", t, c))
        if t is not None and v is not None:
            pairs.append(("V", t, v))
        labels = [f"{name} / {unit}" if unit else name for name, unit in zip(names, units, strict=True)]
        flags = next(
            (j for j, n in enumerate(names) if norm(n) == "over" and norm(units[j]) == "bits"), None
        )
        if flags is not None:
            labels[flags] = "Over / 非正常标志位置掩码"
        info = {
            "格式": "Gamry DTA IVT" if native else "Gamry 风格列式数据",
            "来源": "第三方数据（Gamry 风格表头；装置未验证）",
            "SHA-256": digest,
            "每通道点数": a.shape[1],
            "坐标来源": "按记录列和明确单位读取；未推断参比或面积",
        }
        if tag:
            info["原始数据表"] = tag
        if flags is not None:
            count = int(np.count_nonzero(a[flags]))
            info["过载或异常标志点数"] = count
            info["恢复提示"] = f"原表 Over 有 {count} 点非正常标志；以位置掩码保留，请回查源文件字符串"
        for kind, (xi, gx), (yi, gy) in pairs:
            label = f"{labels[xi]} – {labels[yi]}"
            name = TraceName(" · ".join(v for v in (path.name, tag, label) if v))
            name.metadata = dict(info, 通道=label, 原始横坐标=labels[xi], 原始纵坐标=labels[yi])
            name.source = {n: a[j] for j, n in enumerate(labels) if j not in (xi, yi)}
            x, y = a[xi] * gx, a[yi] * gy
            if not np.isfinite(x).all() or not np.isfinite(y).all():
                raise ValueError("Gamry 单位转换后数值超出范围")
            out.append((name, (kind, x, y, None)))
    return out or None


def read(path):
    """Return None for an unrelated TXT/CSV; never silently parse failed DTA."""
    native = path.suffix.lower() == ".dta"
    with path.open("rb") as stream:
        sample = stream.read(PROBE).lower().replace(b"\0", b"")
        native = native or bool(
            re.match(rb"explain(?:[\t\r\n]|$)", sample.lstrip(b"\xef\xbb\xbf\xff\xfe\r\n \t"))
        )
        if not native and not re.search(
            rb'(?:^|[\t,;\r\n])\s*"?(?:vf|im)\s*(?:[/([]|"?[\t,;\r\n])', sample
        ):
            return None
        stream.seek(0)
        raw = stream.read()
    lines = _decode(raw).splitlines()
    tables = _tables(lines) if native else _export(lines)
    return _curves(path, tables, raw, native)
