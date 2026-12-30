"""Build an exchange candidate from a single user-selected native CV TXT template.

Only the known one-trace template syntax is retained. The original Header/Note text and file path are not copied. No shell, executable or device is
part of this operation. Native acceptance is a separate Windows test.
"""

import hashlib
import io
import math
import re
from dataclasses import fields
from types import SimpleNamespace

import numpy as np

from voltlab.data import TraceName
from voltlab.formats import chi_text
from voltlab.formats.vendor_cv import PARAMETERS, checked

MAX_TEMPLATE = 128 * 1024 * 1024
MAX_HEADER = 16 * 1024
PARAM_KEYS = {k for names in PARAMETERS.values() for k in names if k.isascii()} | {
    "Initial Scan",
    "Init P/N",
    "Final E (V)",
    "Scan Rate (V/s)",
    "Scan Rate (mV/s)",
}
MODELS = {"CHI920D", "CHI660E"}
STAMP = re.compile(r"[A-Za-z]{3,9}\.?\s+\d{1,2},?\s+\d{4}\s+\d{1,2}:\d\d:\d\d")


def fingerprint(item, source):
    """Bind the confirmation to the immutable raw curve and documented settings."""
    h = hashlib.sha256()
    h.update(str(item[0]).encode("utf-8"))
    for f in fields(source):
        value = getattr(source, f.name)
        if f.name in ("x", "y", "f"):
            h.update(np.asarray(value, dtype="<f8").tobytes())
        else:
            h.update(repr((f.name, value)).encode("utf-8"))
    return h.hexdigest()


def template_items(raw, name):
    if len(raw) > MAX_TEMPLATE or not raw or b"\0" in raw:
        raise ValueError("原厂模板须为已核验语法的单条 ASCII/兼容编码 CV TXT")
    path = SimpleNamespace(name=name, read_bytes=lambda: raw)
    items = chi_text.read_text(path, TraceName)
    if len(items) != 1:
        raise ValueError("原厂模板须为完整单通道 CV")
    return items[0]


def matching(source, model):
    names = ("initial", "high", "low", "step", "segments", "quiet", "sens", "rate", "positive")
    for field in names:
        if not math.isclose(getattr(source, field), getattr(model, field), rel_tol=2e-7, abs_tol=0):
            raise ValueError("原厂模板与所选 CV 的已记录扫描条件不符：" + field)
    if model.final is not None and (
        source.final is None or not math.isclose(source.final, model.final, rel_tol=2e-7, abs_tol=0)
    ):
        raise ValueError("原厂模板的终止电位设定与所选记录不符或缺失")
    if source.x.shape != model.x.shape or not np.allclose(source.x, model.x, rtol=0, atol=1e-9):
        raise ValueError("原厂模板的逐点电位轴与所选 CV 不同")


def selected_native(name):
    """Eligibility from the recorded format, not from the chosen template."""
    info = getattr(name, "metadata", None) or {}
    return info.get("格式") == "CHI BIN · 21.02 布局" or (
        str(info.get("Instrument Model", "")).strip() in MODELS
        and str(info.get("Data Source", "")).strip() == "Experiment"
    )


def matching_model(item, source, template, model):
    info = getattr(item[0], "metadata", None) or {}
    template_info = template[0].metadata
    target = str(template_info.get("Instrument Model", "")).strip()
    if not selected_native(item[0]) or target not in MODELS:
        raise ValueError("所选记录未确认已知原厂来源或模板型号不支持")
    recorded = str(info.get("Instrument Model", "")).strip()
    if recorded:
        if recorded != target or str(info.get("Data Source", "")).strip() != "Experiment":
            raise ValueError("原厂模板型号、来源与已记录来源不符")
    elif not np.allclose(source.y, model.y, rtol=5e-4, atol=0):
        # A BIN parser's layout identifier alone does not establish its model.
        # Require the corresponding exported data when the model is absent.
        # Relative tolerance is only for originally printed template current.
        raise ValueError("原始记录未记录型号，须提供同一文件的原厂 TXT（包括原始电流）")
    return target


def safe_header(raw, item, source, model_name):
    lines = chi_text.decode(raw).splitlines()
    output, state = [], "main"
    seen = set()
    parameters = set()
    header_size = 0

    def once(label):
        if label in seen:
            raise ValueError("原厂模板头有重复字段：" + label)
        seen.add(label)

    for line in lines:
        header_size += len(line) + 2
        if header_size > MAX_HEADER:
            raise ValueError("原厂模板头超出当前验证范围")
        clean = line.strip()
        if head := chi_text.header(clean):
            sep, _, names, kind, factor, _ = head
            if (
                state not in ("parameter", "results")
                or kind != "E"
                or names != ["potential/v", "current/a"]
                or factor != 1
                or sep != ","
            ):
                raise ValueError("仅支持已核对的逗号分隔原厂 Potential/V, Current/A 双列 CV 模板")
            if {"date", "method", "file", "header", "note", "source", "model"} - seen:
                raise ValueError("原厂模板缺少日期、方法、File、Header、Note 或型号来源字段")
            output.extend((line, ""))
            return output, sep
        if not clean:
            output.append("")
            continue
        if (header := re.fullmatch(r"(Header:\s*).*", line)) and state == "main":
            once("header")
            state = "header"
            output.append(header[1].rstrip() + " ")
            continue
        if (note := re.fullmatch(r"(Note:\s*).*", line)) and state == "header":
            once("note")
            state = "parameter"
            output.append(note[1].rstrip() + " ")
            continue
        if clean == "Cyclic Voltammetry" and state == "main":
            once("method")
            output.append(line)
            continue
        if STAMP.fullmatch(clean) and state == "main":
            once("date")
            # Preserve the exact date syntax shown by the corresponding
            # original native export. The independent receiver was not proven
            # to accept generated timestamps or unrelated template dates.
            output.append(line)
            continue
        if (file := re.fullmatch(r"(File:\s*).*", line)) and state == "main":
            once("file")
            output.append(file[1].rstrip() + " VoltLab-CHI-CV.txt")
            continue
        if re.fullmatch(r"Instrument Model:\s+" + re.escape(model_name), clean) and state == "main":
            once("model")
            output.append(line)
            continue
        if re.fullmatch(r"Data Source:\s+Experiment", clean) and state == "main":
            once("source")
            output.append(line)
            continue
        if re.fullmatch(r"Results?\s*:\s*", clean) and state == "parameter":
            # The native 1200-point acceptance retained only the initial
            # parameter section, not stale fitted results.
            state = "results"
            continue
        if state == "results":
            continue
        if state == "parameter":
            key, eq, val = clean.partition(" = ")
            if eq and key in PARAM_KEYS and key not in parameters:
                parameters.add(key)
                if key in ("Initial Scan", "Init P/N"):
                    allowed = val.lower() in ("positive", "negative", "pos.", "neg.", "p", "n")
                else:
                    allowed = re.fullmatch(chi_text.NUM, val) is not None
                if allowed:
                    if key == "Scan Rate (mV/s)":
                        raise ValueError("原厂模板需使用 Scan Rate (V/s)，不要用通用交换文本")
                    output.append(clean)
                    continue
        raise ValueError("原厂模板含未核验的头部或参数字段，不能复制：" + clean[:48])
    raise ValueError("原厂模板缺少完整的双列 CV 数据表")


def encode(item, template, template_name="template.txt"):
    source = checked(item)
    template_item = template_items(template, template_name)
    model = checked(template_item)
    matching(source, model)
    if source.date.replace(tzinfo=None, microsecond=0) != model.date.replace(tzinfo=None, microsecond=0):
        raise ValueError("只接受同一原始实验时间的原厂模板，不生成未核验的日期头")
    target = matching_model(item, source, template_item, model)
    header, sep = safe_header(template, item, source, target)
    # Preserve the parsed original X/Y numeric values, not the displayed or
    # processed graph. An explicit last CRLF is required by the vendor reader.
    stream = io.StringIO(newline="")
    for line in header:
        stream.write(line + "\r\n")
    for x, y in zip(source.x, source.y, strict=True):
        stream.write(f"{x:.17g}{sep} {y:.17g}\r\n")
    try:
        return stream.getvalue().encode("ascii"), source.warning
    except UnicodeEncodeError:
        raise ValueError("原厂模板结构含未核验的非 ASCII 字符") from None
