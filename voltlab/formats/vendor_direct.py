"""Single-channel CHI TXT from a verified, unchanged source. No device access."""

import hashlib
import io
import math
import re
from dataclasses import dataclass

import numpy as np

from voltlab.formats.chi_archive import sweep
from voltlab.formats.chi_text import NUM, TITLES
from voltlab.formats.vendor_cv import PARAMETERS, acquisition_time, agreed, checked
from voltlab.formats.vendor_cv_template import MODELS, STAMP

# 21.02 month strings at 0xC3EFCC–0xC3F050, not the host's locale.
MONTHS = "Jan. Feb. Mar. Apr. May June July Aug. Sept. Oct. Nov. Dec.".split()
# 0x595B00 dispatches CV/LSV/i-t to 0x595BA0, 0x595C3F and 0x596375.
# These are the ordered emitted keys when the optional branches are off.
FIELDS = {
    "CV": (
        "Init E (V)",
        "High E (V)",
        "Low E (V)",
        "Init P/N",
        "Scan Rate (V/s)",
        "Segment",
        "Sample Interval (V)",
    ),
    "LSV": ("Init E (V)", "Final E (V)", "Scan Rate (V/s)", "Sample Interval (V)"),
    "i-t": ("Init E (V)", "Sample Interval (s)", "Run Time (sec)"),
}
TAIL = ("Quiet Time (sec)", "Sensitivity (A/V)")
STAMP_KEY = "原厂双列 TXT 核对"
WARNING = (
    "只另存原始列，不应用参比、面积、符号、视图或后处理变换。"
    "路径、备注和结果段不会带出。原厂 BIN 存储为单精度，请保留 VLT。"
    "已用 21.02 核对单通道示例，转存后的 BIN 不替代原始文件。"
)


@dataclass(frozen=True)
class Original:
    method: str
    header: str
    x: np.ndarray
    y: np.ndarray
    warning: str = WARNING


def _date(info):
    d = acquisition_time(info)
    if info["格式"] == "TXT / CSV":
        stamp = info["实验时间"]
        if not STAMP.fullmatch(stamp) or not stamp.isascii():
            raise ValueError("原厂 TXT 日期格式未核对")
        return stamp
    return f"{MONTHS[d.month - 1]} {d.day}, {d.year}   {d:%H:%M:%S}"


def _values(item, method, info, x):
    if method == "CV":
        cv = checked(item)
        return (
            cv.initial,
            cv.high,
            cv.low,
            "P" if cv.positive else "N",
            cv.rate,
            cv.segments,
            cv.step,
            cv.quiet,
            cv.sens,
        )
    start = agreed(info, PARAMETERS["initial"])
    quiet = agreed(info, PARAMETERS["quiet"])
    sens = agreed(info, PARAMETERS["sens"])
    if quiet < 0 or sens <= 0:
        raise ValueError("静置时间或灵敏度无效")
    if method == "LSV":
        end = agreed(info, ("终止电位 / V", "Final E (V)"))
        step = agreed(info, PARAMETERS["step"])
        rate = agreed(info, ("扫速 / mV s⁻¹", "Scan Rate (V/s)"), factor={"扫速 / mV s⁻¹": 1000})
        if step <= 0 or rate <= 0 or not math.isclose(float(item[0].scan), rate * 1000, rel_tol=2e-7):
            raise ValueError("LSV 电位间隔或扫速不符")
        expected = sweep("LSV", [start, end, 0, 0, rate, 0, 0, 1, step], len(x))
        if not np.allclose(x, expected, rtol=0, atol=1e-9):
            raise ValueError("LSV 原始电位轴与扫描条件不符")
        return start, end, rate, step, quiet, sens
    dt = agreed(info, ("采样间隔 / s", "Sample Interval (s)"))
    duration = agreed(info, ("运行时间设定 / s", "Run Time (sec)"))
    if dt <= 0 or duration <= 0 or not math.isclose(len(x) * dt, duration, rel_tol=2e-7):
        raise ValueError("i–t 点数、运行时间及采样间隔不一致")
    if not np.allclose(x, dt * np.arange(1, len(x) + 1), rtol=1e-12, atol=0):
        raise ValueError("i–t 须从首个间隔开始，时间轴不得缺点或被修正")
    return start, dt, duration, quiet, sens


def _column(method):
    return ("Time/sec" if method == "i-t" else "Potential/V"), "Current/A"


def _parameter(key, value):
    # BIN settings have already been decoded from single precision by chi_archive.
    text = (
        value
        if isinstance(value, str)
        else format(value, ".7g").replace("e-0", "e-").replace("e+0", "e+")
    )
    return f"{key} = {text}"


def original(item):
    name, (kind, x, y, f) = item
    info = name.metadata
    method = name.technique
    model = info.get("Instrument Model")
    if (
        method not in FIELDS
        or info.get("方法") != method
        or model not in MODELS
        or info.get("Data Source") != "Experiment"
        or info.get("格式") not in ("TXT / CSV", "CHI BIN · 21.02 布局")
    ):
        raise ValueError("仅支持已核对来源的原厂单通道 CV、LSV 或 i–t")
    if (
        kind != ("t" if method == "i-t" else "E")
        or f is not None
        or getattr(name, "source", None)
        or any(
            info.get(k)
            for k in (
                "恢复提示",
                "通道",
                "核验范围",
                "未参与计算的尾部 / 字节",
                "内置电阻",
                "原厂交换附加设置",
            )
        )
        or "外接模拟电解池" in info
        or "接收状态" in info
        or info.get("数据范围") == "导出片段"
    ):
        raise ValueError("原厂交换仅支持完整的原始双列，不能使用截断、复原或附带其他信号的记录")
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    if (
        x.ndim != 1
        or x.shape != y.shape
        or len(x) < 2
        or info.get("每通道点数") != len(x)
        or not np.isfinite(x).all()
        or not np.isfinite(y).all()
    ):
        raise ValueError("原厂双列点数或数据无效")
    with np.errstate(over="ignore", under="ignore"):
        narrow = y.astype(np.float32)
    if not np.isfinite(narrow).all() or np.any((y != 0) & (narrow == 0)):
        raise ValueError("电流超出原厂 BIN 可表示范围")
    fields = FIELDS[method] + TAIL
    values = _values(item, method, info, x)
    if info["格式"] == "TXT / CSV":
        # Preserve exact numeric text, after accepting only native parameter tokens.
        params = [_parameter(k, info[k]) for k in fields]
        for k in fields:
            if (
                not isinstance(info[k], str)
                or not info[k].isascii()
                or not re.fullmatch("[PN]" if k == "Init P/N" else NUM, info[k])
            ):
                raise ValueError("原厂 TXT 参数不是已核对的数值")
    else:
        params = [_parameter(k, v) for k, v in zip(fields, values, strict=True)]
    lines = [
        _date(info),
        TITLES[method],
        f"File: VoltLab-CHI-{method}.txt",
        "Data Source:  Experiment",
        f"Instrument Model:  {model}",
        "Header: ",
        "Note: ",
        "",
        *params,
        "",
        ", ".join(_column(method)),
        "",
        "",
    ]
    return Original(method, "\r\n".join(lines), x, y)


def _digest(record, info):
    h = hashlib.sha256(record.header.encode("ascii"))
    h.update(info["SHA-256"].encode("ascii"))
    for a in record.x, record.y:
        h.update(np.ascontiguousarray(a, dtype="<f8"))
    return h.hexdigest()


def remember(item, *, lines=None, names=None, sep=None):
    """Optional evidence at initial import only. Never preserve paths or header text."""
    name = item[0]
    info = name.metadata
    method = name.technique
    if method not in FIELDS or info.get("Instrument Model") not in MODELS:
        return
    if lines is not None:
        if any(line.startswith(("Data Proc:", "4-electrode")) for line in lines):
            info["原厂交换附加设置"] = "原厂文件标记了数据处理或四电极测量"
            return
        if sep != "," or tuple(names) != _column(method) or len(lines) < 7 or lines[1] != TITLES[method]:
            return
        if not all(
            lines[i].startswith(label + ":")
            for i, label in enumerate(("File", "Data Source", "Instrument Model", "Header", "Note"), 2)
        ):
            return
        keys = FIELDS[method] + TAIL
        if len(lines) != 7 + len(keys) or any(
            not line.startswith(key + " = ") for line, key in zip(lines[7:], keys, strict=True)
        ):
            return
    try:
        candidate = original(item)
        info[STAMP_KEY] = _digest(candidate, info)
    except (ValueError, TypeError, KeyError, OverflowError):
        # A readable curve need not be exportable. Preserve ordinary import.
        return


def checked_original(item):
    info = getattr(item[0], "metadata", None) or {}
    if STAMP_KEY not in info:
        return None
    try:
        record = original(item)
        if _digest(record, info) == info[STAMP_KEY]:
            return record
    except (TypeError, KeyError, OverflowError, AttributeError):
        pass
    raise ValueError("原厂交换所需的来源、参数或原始列发生变化，请重新导入原文件")


def write(record, stream):
    stream.write(record.header.encode("ascii"))
    for x, y in zip(record.x, record.y, strict=True):
        stream.write(f"{x:.17g}, {y:.17g}\r\n".encode("ascii"))


def encode(record):
    stream = io.BytesIO()
    write(record, stream)
    return stream.getvalue()
