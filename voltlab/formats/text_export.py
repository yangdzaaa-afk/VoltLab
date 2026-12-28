"""Readable tables for BIN conversion. Keep acquired units, channel order and numeric precision."""

import csv
import io
from dataclasses import dataclass

import numpy as np

from voltlab.formats.chi_text import TITLES

SEPARATORS = {"csv": ",", "tab": "\t", "space": " ", "lines": "\n"}
HEADERS = {
    "E": ("Potential/V", "Current/A"),
    "t": ("Time/sec", "Current/A"),
    "V": ("Time/sec", "Potential/V"),
    "U": ("Time/sec", "Voltage/V"),
    "C": ("Time/sec", "Charge/C"),
}


@dataclass(frozen=True)
class Options:
    separator: str = "tab"
    digits: int = 0
    interval: int = 1
    memo: bool = True
    parameters: bool = True
    results: bool = False
    data: bool = True
    currentSign: str = "record"

    def __post_init__(self):
        flags = self.memo, self.parameters, self.results, self.data
        if not all(type(v) is bool for v in flags) or not any(flags):
            raise ValueError("请至少选择一种输出内容")
        if self.separator not in SEPARATORS:
            raise ValueError("请选择逗号、制表符、空格或换行")
        if type(self.digits) is not int or not 0 <= self.digits <= 10:
            raise ValueError("请选择完整精度或 1 至 10 位有效数字")
        if type(self.interval) is not int or not 1 <= self.interval <= 1_000_000:
            raise ValueError("取点间隔应为 1 至 1000000 的整数")
        if self.currentSign not in ("record", "anodic", "cathodic"):
            raise ValueError("请确认原始电流的正方向")

    @property
    def suffix(self):
        return ".csv" if self.separator == "csv" and self.data else ".txt"


@dataclass(frozen=True)
class Table:
    names: tuple
    values: tuple
    label: str = ""
    warning: str = ""

    def __post_init__(self):
        if len(self.names) != len(self.values) or len({len(a) for a in self.values}) != 1:
            raise ValueError("通道点数与列名不匹配")
        if not all(np.isfinite(a).all() for a in self.values):
            raise ValueError("数值表有非有限值")

    def count(self, interval):
        return len(range(0, len(self.values[0]), interval))


def tables(items):
    """One common abscissa per table. SSF segments may have different axes and durations."""
    if not items:
        raise ValueError("文件没有可转换的数据")
    name, (kind, x, y, f) = items[0]
    key = name.technique
    if key == "SSF":
        return [Table(HEADERS[k], (u, v), n.metadata["通道"]) for n, (k, u, v, _) in items]
    if not all(np.array_equal(x, d[1]) for _, d in items):
        raise ValueError("不同通道的横坐标不一致")
    columns = tuple(d[2] for _, d in items)
    if key in ("IMP", "IMPT", "IMPE"):
        if key == "IMP":
            # The in-memory Nyquist ordinate is -Im, the stored value and text column are Im.
            axis, real, imag = f, x, -y
            mag = np.hypot(real, imag)
        else:
            axis = x
            mag, real, imag = columns
        header = {"IMP": "Freq/Hz", "IMPE": "Potential/V", "IMPT": "time/s"}[key]
        names = (header, "Z'/ohm", 'Z"/ohm', "Z/ohm", "Phase/deg")
        phase = np.degrees(np.arctan2(imag, real))
        return [Table(names, (axis, real, imag, mag, phase))]
    if key == "TAFEL":
        if np.any(y == 0):
            return [Table(HEADERS[kind], (x, y), warning="含零电流，保留全部点，省略未定义的对数列")]
        return [Table((*HEADERS[kind], "log(i/A)"), (x, y, np.log10(np.abs(y)).astype(np.float32)))]
    if key in ("ACV", "SHACV"):
        names = ("Potential/V", "Total(i/A)", "In-phase(i/A)", "Out-of-phase(i/A)")
    elif key in ("SWV", "DPA"):
        names = ("Time/s" if key == "DPA" else "Potential/V", "Diff(i/A)", "For(i/A)", "Rev(i/A)")
    elif key == "DDPA":
        names = ("Time/s", "i1/A", "i2/A", "i3/A", "i4/A")
    elif key == "BE":
        names = ("Time/sec", "Charge/C", "Current/A")
        columns = columns[::-1]
    elif key == "ECN" and len(columns) == 2:
        names = ("Time/sec", "Current/A", "Voltage/V")
    else:
        names = HEADERS[kind]
    return [Table(names, (x, *columns))]


def line_text(value):
    return " ".join(str(value).splitlines()).replace("\0", "")


def preamble(name, opts, result_lines):
    info = name.metadata
    if opts.memo:
        yield TITLES.get(name.technique, name.technique)
        yield "# 来源 · " + line_text(str(name).removesuffix(" · " + info.get("通道", "")))
        if info.get("实验时间"):
            yield "# 实验时间 · " + info["实验时间"]
    if opts.parameters:
        if not opts.memo:
            yield TITLES.get(name.technique, name.technique)
        if name.scan:
            yield f"Scan Rate (mV/s) = {name.scan!r}"
        skip = {
            "格式",
            "方法",
            "原厂名称",
            "实验时间",
            "每通道点数",
            "方法编号",
            "通道",
            "SHA-256",
            "扫速 / mV s⁻¹",
        }
        for field, value in info.items():
            if field not in skip:
                yield f"# {field} · {line_text(value)}"
        if opts.data:
            yield "# 有效数字 · " + (str(opts.digits) if opts.digits else "完整精度")
            yield f"# 取点间隔 · {opts.interval}"
    if opts.results:
        for result in result_lines:
            yield "# " + line_text(result)


def rows(table, opts):
    sep = SEPARATORS[opts.separator]
    if table.label:
        yield "Channel " + table.label.split()[1] + ":"
    if sep == "\n":
        yield "# VoltLab · 每个数值单独一行"
    if sep == ",":
        buf = io.StringIO()
        csv.writer(buf, lineterminator="").writerow(table.names)
        yield buf.getvalue()
    else:
        yield ("\t" if sep == "\n" else sep).join(table.names)
    spec = f".{opts.digits}g" if opts.digits else ""
    for record in zip(*(a[:: opts.interval] for a in table.values), strict=True):
        yield sep.join(format(float(v), spec) for v in record)


def lines(name, blocks, opts, results=()):
    yield from preamble(name, opts, results)
    if opts.data:
        for table in blocks:
            yield from rows(table, opts)
