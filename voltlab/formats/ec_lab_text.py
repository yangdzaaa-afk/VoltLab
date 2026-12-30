"""Import explicitly labelled EC-Lab-style potential, current and time tables.

This recognises the column convention, not the instrument or experiment. It
keeps the original sample order, never infers a reference/area, and leaves
other TXT/CSV conventions to the existing reader.
"""

import csv
import hashlib
import re
from dataclasses import dataclass

import numpy as np

from voltlab.data import TraceName
from voltlab.formats.chi_text import (
    CURRENT,
    IMP_FREQ_KEYS,
    IMP_IMAG_KEYS,
    IMP_REAL_KEYS,
    TIME,
    VOLT,
    norm,
)

PROBE = 256 * 1024
MAX_HEADER_LINES = 20_000
MAX_COLUMNS = 128
KEYS = frozenset(("ewe", "<ewe>", "iwe", "<iwe>", "<i>"))
IMPEDANCE_KEYS = IMP_REAL_KEYS | IMP_IMAG_KEYS | {"|z|", "phase(z)"}
DECIMAL_COMMA = re.compile(r"[+-]?(?:\d+,\d+|,\d+)(?:[eE][+-]?\d+)?\Z")


@dataclass(frozen=True)
class Header:
    line: int
    separator: str
    names: tuple
    time: tuple | None
    potential: tuple | None
    currents: tuple

    @property
    def score(self):
        return (self.time is not None) + (self.potential is not None) + len(self.currents)


def _parts(label):
    # BioLogic ASCII labels use '/', while user-selected TXT columns may use
    # parentheses. A second slash (e.g. mA/cm²) must never be interpreted as A.
    match = re.fullmatch(r"([a-z<>]+)(?:/([^/]+)|\(([^()]*)\)|\[([^\[\]]*)\])", norm(label))
    if match:
        return match[1], next(x for x in match.groups()[1:] if x is not None)
    return "", ""


def _cells(line, separator):
    result = [
        s.strip()
        for s in next(csv.reader([line], delimiter=separator, strict=True, skipinitialspace=True))
    ]
    # EC-Lab ASCII exports can have a trailing delimiter in both the header
    # and each row. A missing value in a named column is still an error.
    while result and result[-1] == "":
        result.pop()
    return result


def _is_impedance(names):
    # Impedance files often also contain DC Ewe and I. Never turn these
    # auxiliary values into a spurious polarization/current-time result.
    keys = {norm(v).lstrip("-").partition("/")[0] for v in names}
    # Bare Im can also be a current signal in non-impedance tables; only
    # the new short Re/Im aliases paired with a frequency identify impedance.
    return bool(keys & (IMPEDANCE_KEYS - {"re", "im"})) or bool(
        keys & IMP_FREQ_KEYS and keys & {"re", "im"}
    )


def _header(lines):
    signature = next((row.strip().lower() for row in lines if row.strip()), "") == "ec-lab ascii file"
    for i, line in enumerate(lines[:MAX_HEADER_LINES]):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        for sep in ("\t", ";", ","):
            if sep not in line:
                continue
            try:
                names = _cells(line, sep)
            except (csv.Error, StopIteration):
                continue
            if len(names) < 2:
                continue
            fields = [_parts(n) for n in names]
            if not signature and not any(key in KEYS for key, _ in fields):
                continue
            if _is_impedance(names):
                return None
            times = []
            potentials = []
            currents = []
            for j, (key, unit) in enumerate(fields):
                if key in ("time", "t") and unit in TIME:
                    times.append((j, TIME[unit]))
                elif key in ("ewe", "<ewe>", "e", "potential") and unit in VOLT:
                    potentials.append((j, VOLT[unit]))
                elif key in ("i", "<i>", "iwe", "<iwe>", "current") and unit in CURRENT:
                    currents.append((j, CURRENT[unit]))
            if not (times and (potentials or currents) or potentials and currents):
                continue
            if (
                len(times) > 1
                or len(potentials) > 1
                or len(names) > MAX_COLUMNS
                or any(not n for n in names)
                or len(set(names)) != len(names)
            ):
                raise ValueError("EC-Lab 风格表头存在重名列、多个坐标或列数异常，请核对导出列")
            return Header(
                i,
                sep,
                tuple(names),
                next(iter(times), None),
                next(iter(potentials), None),
                tuple(currents),
            )
    return None


def _representation(raw):
    # ASCII headings can coexist with a locale-specific µ character. Choose
    # the decoding that actually recognises the largest number of explicit
    # scientific columns, preferring UTF-8 and the existing Chinese convention.
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        choices = ("utf-16",)
    else:
        choices = ("utf-8-sig", "gb18030", "cp1252")
    best = None
    for encoding in choices:
        try:
            body = raw.decode(encoding)
        except UnicodeError:
            continue
        lines = body.replace("\r\r\n", "\n").splitlines()
        header = _header(lines)
        if header is not None and (best is None or header.score > best[0].score):
            best = (header, lines)
        if encoding in ("utf-8-sig", "utf-16"):
            # A successful Unicode decode does not need an alternative guess.
            break
    return best


def _number(cell, separator):
    if separator != "," and DECIMAL_COMMA.fullmatch(cell):
        cell = cell.replace(",", ".")
    return float(cell)


def _arrays(header, lines):
    values = []
    for i, line in enumerate(lines[header.line + 1 :], header.line + 2):
        if not line.strip():
            continue
        try:
            cells = _cells(line, header.separator)
            if len(cells) != len(header.names):
                raise ValueError
            values.append([_number(cell, header.separator) for cell in cells])
        except (ValueError, OverflowError, csv.Error) as exc:
            raise ValueError(f"EC-Lab 风格数据第 {i} 行无效，应包含 {len(header.names)} 个数值") from exc
    if len(values) < 2:
        raise ValueError("EC-Lab 风格数据有效点不足")
    a = np.asarray(values, dtype=float).T
    if not np.isfinite(a).all():
        raise ValueError("EC-Lab 风格数据存在非有限数值")
    return a


def read(path):
    """Return None when no supported explicit third-party heading is found."""
    with path.open("rb") as stream:
        sample = stream.read(PROBE).lower().replace(b"\0", b"")
        if not any(b in sample for b in (b"ewe", b"<i>", b"iwe", b"ec-lab ascii file")):
            return None
        stream.seek(0)
        raw = stream.read()
    representation = _representation(raw)
    if representation is None:
        return None
    header, lines = representation
    a = _arrays(header, lines)
    pairs = []
    if header.potential is not None:
        pairs.extend(("E", header.potential, y) for y in header.currents)
    if header.time is not None:
        pairs.extend(("t", header.time, y) for y in header.currents)
        if header.potential is not None:
            pairs.append(("V", header.time, header.potential))
    base = {
        "格式": "EC-Lab 表头 TXT / CSV",
        "来源": "第三方列式数据（EC-Lab 风格表头；装置未验证）",
        "SHA-256": hashlib.sha256(raw).hexdigest(),
        "每通道点数": len(a[0]),
        "坐标来源": "按明确表头和单位读取；未推断参比或面积",
    }
    out = []
    for kind, (xi, xgain), (yi, ygain) in pairs:
        label = f"{header.names[xi]} – {header.names[yi]}"
        name = TraceName(path.name + (" · " + label if len(pairs) > 1 else ""))
        name.metadata = dict(base, 原始横坐标=header.names[xi], 原始纵坐标=header.names[yi])
        if len(pairs) > 1:
            name.metadata["通道"] = label
        name.source = {n: a[j] for j, n in enumerate(header.names) if j not in (xi, yi)}
        x, y = a[xi] * xgain, a[yi] * ygain
        if not np.isfinite(x).all() or not np.isfinite(y).all():
            raise ValueError("电位或电流超出有效数值范围")
        out.append((name, (kind, x, y, None)))
    return out
