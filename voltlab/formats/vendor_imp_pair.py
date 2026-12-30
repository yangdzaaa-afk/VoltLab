"""Read-only CHI IMP BIN/TXT pair audit before authorizing any native writer.

The repository's documented File Conversion comparison has exactly five
columns. No EIS parameter-block fixture is bundled, so this module does not
manufacture a native TXT or infer missing acquisition metadata.
"""

import hashlib
import re
from dataclasses import dataclass
from decimal import Decimal

import numpy as np

from voltlab.formats import chi_archive, chi_text
from voltlab.formats.dataio import binary_bundle
from voltlab.formats.vendor_cv import acquisition_time
from voltlab.formats.vendor_cv_template import MAX_HEADER, MAX_TEMPLATE, MODELS, STAMP

COLUMNS = ("Freq/Hz", "Z'/ohm", 'Z"/ohm', "Z/ohm", "Phase/deg")
NORMALIZED = tuple(map(chi_text.norm, COLUMNS))
MAX_POINTS = 1_000_000
NUM = re.compile(chi_text.NUM)


@dataclass(frozen=True)
class PairProof:
    binary_sha256: str
    template_sha256: str
    model: str
    points: int
    timestamp: str
    parameters: tuple[tuple[str, str], ...]
    header_fields: tuple[str, ...]
    max_delta: tuple[float, ...]


def parse_template(raw):
    """Read actual rows with their printed quanta and reject ambiguous headers."""
    if not raw or len(raw) > MAX_TEMPLATE or b"\0" in raw:
        raise ValueError("原厂 IMP 配套 TXT 大小或编码异常")
    lines = chi_text.decode(raw).splitlines()
    header = None
    seen = set()
    info, params, fields = {}, {}, []
    used = 0
    phase = "main"
    for i, line in enumerate(lines):
        used += len(line.encode("utf-8")) + 2
        if used > MAX_HEADER:
            raise ValueError("原厂 IMP 配套 TXT 头超过已核对范围")
        line = line.strip()
        if not line:
            continue
        if tuple(chi_text.norm(v) for v in line.split(",")) == NORMALIZED:
            header = i
            break
        if STAMP.fullmatch(line) and phase == "main":
            key = "date"
            info["实验时间"] = line
        elif line == chi_text.TITLES["IMP"] and phase == "main":
            key = "method"
        elif re.fullmatch(r"File:.*", line) and phase == "main":
            key = "file"
        elif re.fullmatch(r"Instrument Model:\s+\S+", line) and phase == "main":
            key = "model"
            info["Instrument Model"] = line.partition(":")[2].strip()
        elif re.fullmatch(r"Data Source:\s+Experiment", line) and phase == "main":
            key = "source"
        elif re.fullmatch(r"Header:.*", line) and phase == "main":
            key = "header"
            phase = "header"
        elif re.fullmatch(r"Note:.*", line) and phase == "header":
            key = "note"
            phase = "parameters"
        elif phase == "parameters" and line == "Imp FT":
            key = "Imp FT"
        elif phase == "parameters" and re.fullmatch(r"Results?\s*:\s*", line):
            key = "results"
            phase = "results"
        elif phase == "results":
            # Report the presence of this section, but do not use derived fits
            # as acquisition evidence and never copy result text to an output.
            continue
        elif phase == "parameters" and " = " in line:
            param, _, value = line.partition(" = ")
            if (
                not param.isascii()
                or not param
                or not value.isascii()
                or len(param) > 72
                or len(value) > 96
            ):
                raise ValueError("原厂 IMP TXT 参数格式异常")
            key = "parameter " + param
            params[param] = value
        else:
            # Deliberately report unknown structure instead of silently
            # treating it as user notes or results.
            raise ValueError("原厂 IMP TXT 含未核对的头部结构")
        if key in seen:
            raise ValueError("原厂 IMP TXT 重复字段：" + key)
        seen.add(key)
        fields.append(key)
    required = {"date", "method", "file", "header", "note", "model", "source"}
    if header is None or not required <= seen or info.get("Instrument Model") not in MODELS or not params:
        raise ValueError("缺少完整原厂 IMP 配套 TXT、已支持的型号或采集参数")
    rows, quanta = [], []
    for line in lines[header + 1 :]:
        if not line.strip():
            continue
        if len(rows) >= MAX_POINTS:
            raise ValueError("原厂 IMP TXT 点数超范围")
        values = tuple(v.strip() for v in line.split(","))
        if len(values) != 5 or any(len(v) > 64 or NUM.fullmatch(v) is None for v in values):
            raise ValueError("原厂 IMP TXT 数据行不是五列有限数值")
        decimals = tuple(Decimal(v) for v in values)
        # Cap exponents before materializing powers. A coarse printed number
        # has no useful evidence of matching the independent raw record.
        exps = tuple(v.as_tuple().exponent for v in decimals)
        if any(not -300 <= k <= 300 for k in exps):
            raise ValueError("原厂 IMP TXT 数值精度异常")
        rows.append(tuple(map(float, decimals)))
        quanta.append(tuple(10.0**k for k in exps))
    table = np.asarray(rows, dtype=float)
    if len(rows) < 2 or not np.isfinite(table).all() or np.min(table[:, 0]) <= 0:
        raise ValueError("原厂 IMP TXT 点数、频率或数值异常")
    return info, tuple(params.items()), tuple(fields), table, np.asarray(quanta)


def verify_pair(binary, template):
    """Independently match every raw frequency and signed impedance component.

    Also verifies both derived columns within their printed half-unit, matching
    the project's existing File Conversion numeric comparison. It reports
    evidence, not a native receiver acceptance or an EIS metadata mapping.
    """
    if len(binary) > MAX_TEMPLATE:
        raise ValueError("原厂 IMP BIN 大小超范围")
    record = chi_archive.unpack(binary)
    if record.key != "IMP" or record.data.shape[1] != 4 or record.axis is not None:
        raise ValueError("只支持原厂单条 IMP 频率扫描记录")
    if record.metadata.get("未参与计算的尾部 / 字节") or record.metadata.get("核验范围"):
        raise ValueError("原厂 IMP BIN 含未核验附加区，不能认定为完整交换模板")
    if not np.array_equal(record.data[:, 0], record.data[:, 1]):
        raise ValueError("原厂 IMP BIN 两个频率列不逐点一致")
    (item,) = binary_bundle("source.bin", binary)
    name, (kind, real, neg_imag, frequency) = item
    if kind != "Z" or not 2 <= len(frequency) <= MAX_POINTS:
        raise ValueError("原厂 IMP BIN 点数不合要求")
    info, params, fields, observed, quantum = parse_template(template)
    date = acquisition_time(name.metadata)
    if date != acquisition_time(info):
        raise ValueError("原厂 IMP BIN 与 TXT 实验时间不一致")
    if observed.shape != (len(frequency), 5):
        raise ValueError("原厂 IMP BIN 与 TXT 完整点数不一致")
    imaginary = -neg_imag
    mag = np.hypot(real, imaginary)
    # A phase at zero impedance is mathematically undefined, and no native
    # convention at that degenerate point has been independently established.
    if np.any(mag == 0):
        raise ValueError("原厂 IMP 含零阻抗点，相角无法核定")
    phase = np.degrees(np.arctan2(imaginary, real))
    expected = np.column_stack((frequency, real, imaginary, mag, phase))
    delta = np.abs(expected - observed)
    # Avoid letting a coarse integer representation prove matches at small
    # values. Numerical values equal to the source are always acceptable.
    # Exact zero sign may be meaningful only in the original BIN; never
    # manufacture or overwrite it based on a text value.
    half = np.minimum(quantum * 0.5000001, np.abs(expected) * 5e-4)
    # The actual 21.02 file prints the phase with one decimal degree.
    half[:, 4] = np.minimum(quantum[:, 4] * 0.5000001, 0.05000001)
    allowed = half + np.abs(expected) * 1e-14
    errors = np.argwhere(delta > allowed)
    if len(errors):
        row, col = errors[0]
        raise ValueError(f"原厂 IMP BIN/TXT 第 {row + 1} 行 {COLUMNS[col]} 超出文本精度或数值冲突")
    return PairProof(
        hashlib.sha256(binary).hexdigest(),
        hashlib.sha256(template).hexdigest(),
        info["Instrument Model"],
        len(frequency),
        date.isoformat(sep=" "),
        params,
        fields,
        tuple(map(float, delta.max(axis=0))),
    )
