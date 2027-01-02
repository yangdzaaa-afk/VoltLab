"""Validated presentation settings. Never rename or rescale the stored observations."""

import json
import math
import os
import re
import uuid
from numbers import Real

from matplotlib.colors import to_hex

from voltlab.workflow import sessions

CHOICES = {
    "layout": ("single", "double"),
    "timeUnit": ("auto", "s", "min", "h"),
    "voltageUnit": ("auto", "V", "mV", "µV", "nV"),
    "chargeUnit": ("auto", "C", "mC", "µC", "nC", "pC"),
    "unit": ("auto", "A", "mA", "µA", "nA", "pA"),
    "legend": ("auto", "off", "on"),
    "legendLabels": ("file", "rate"),
    "legendPos": (
        "best",
        "upper right",
        "upper left",
        "lower left",
        "lower right",
        "center right",
        "center left",
    ),
    "points": ("auto", "on", "off"),
    "aspect": ("equal", "auto"),
    "fontFace": ("", "Arial", "Times New Roman", "Calibri", "Microsoft YaHei"),
    "grid": ("off", "both", "x", "y"),
    "cursorMode": ("point", "free", "off"),
}
SIZES = {"fontScale": (0.7, 1.25), "lineWidth": (0.5, 8)}
LINES = {"": "-", "solid": "-", "dashed": "--", "dotted": ":", "dashdot": "-.", "none": "none"}
MARKS = {
    "": None,
    "off": None,
    "circle": "o",
    "square": "s",
    "triangle": "^",
    "diamond": "D",
    "cross": "x",
    "plus": "+",
}


def preferences(data):
    """Only global appearance defaults. Exclude axes, labels and per-file metadata."""
    result = {}
    for key, choices in CHOICES.items():
        if key in data:
            if data[key] not in choices:
                raise ValueError("不支持的图形选项 " + key)
            result[key] = data[key]
    for key, (lo, hi) in SIZES.items():
        if key in data:
            val = data[key]
            if val != "" and not lo <= float(val) <= hi:
                raise ValueError("图形字号比例限 0.7–1.25，线宽限 0.5–8 pt")
            result[key] = str(val)
    return result


def profile(cmd, data):
    p = sessions.home() / "plot-preferences.json"
    if cmd == "readPlotStyle":
        if not p.exists():
            return {}
        if p.stat().st_size > 32768:
            raise ValueError("个人图形设置无法读取")
        return preferences(json.loads(p.read_text(encoding="utf-8")))
    if cmd != "savePlotStyle":
        raise ValueError("未知图形操作")
    settings = preferences(data)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix("." + uuid.uuid4().hex + ".tmp")
    try:
        tmp.write_text(json.dumps(settings, ensure_ascii=False), encoding="utf8")
        os.replace(tmp, p)
    finally:
        tmp.unlink(missing_ok=True)
    return settings


def configure(matplotlib, cfg):
    opt = preferences(cfg)
    rc = matplotlib.rcParams
    if opt.get("fontFace"):
        rc["font.family"] = [opt["fontFace"], "Arial", "Microsoft YaHei"]
    if opt.get("fontScale"):
        for key in ("axes.labelsize", "legend.fontsize", "xtick.labelsize", "ytick.labelsize"):
            rc[key] = float(rc[key]) * float(opt["fontScale"])
    if opt.get("lineWidth"):
        rc["lines.linewidth"] = float(opt["lineWidth"])


def plain(s, maxlen=60):
    if not isinstance(s, str) or len(s) > maxlen or any(ord(ch) < 32 for ch in s):
        raise ValueError("图例或标题过长，或包含换行等控制字符")
    return s.strip()


def custom(value):
    if not value:
        return {}
    if isinstance(value, str):
        value = json.loads(value)
    if not isinstance(value, list) or len(value) > 2000:
        raise ValueError("每组最多编辑 2000 条曲线")
    styles = {}
    for item in value:
        key = (item["name"], int(item.get("which", 0)))
        color = item.get("color", "")
        line = item.get("line", "")
        marker = item.get("marker", "")
        if color and not re.fullmatch("#[0-9a-fA-F]{6}", color):
            raise ValueError("曲线颜色无效")
        if line not in LINES or marker not in MARKS:
            raise ValueError("曲线线型或符号无效")
        if line == "none" and not MARKS[marker]:
            raise ValueError("隐藏连线时，请选择一款数据点符号")
        styles[key] = dict(alias=plain(item.get("alias", ""), 36), color=color, line=line, marker=marker)
    return styles


_FILE_ENDING = re.compile(r"(?i)\.(bin|txt|csv|tsv|dat|tmp|vlrx|vlt)(?=$| · )")
_UNNAMED = {"", "未命名", "未命名曲线", "untitled", "unnamed"}


def _legend_identity(name):
    """Separate a presentation label from the unchanged source identity."""
    source = "".join(" " if ord(c) < 32 else c for c in str(name)).strip()
    method = getattr(name, "technique", None)
    # Do not infer CV versus LSV from an arbitrary potential trace.
    if not isinstance(method, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,15}", method):
        method = "Curve"
    elif method.casefold() == "i-t":
        method = "i-t"
    else:
        method = method.upper()

    # Trial provenance remains in the source identity, not in every plotted
    # legend. User-assigned archive filenames take priority over trial names.
    info = getattr(name, "metadata", None) or {}
    archive_name = info.get("展示归档文件名")
    plan = info.get("试读方案")
    title = (
        archive_name
        if isinstance(archive_name, str)
        else (plan.get("name") if isinstance(plan, dict) else None)
    )
    if isinstance(title, str):
        title = "".join(" " if ord(c) < 32 else c for c in title).strip()
        if archive_name:
            title = re.sub(r"(?i)\.vlt$", "", title)
        elif title.casefold() in _UNNAMED or title.casefold() == method.casefold():
            title = ""
        if title:
            channel = info.get("通道")
            if isinstance(channel, str) and channel:
                title += " · " + channel
            if "标记序号" in info:
                title += " · 标记 " + str(info["标记序号"])
            return title, method
        return None, method

    # A real filename is named, even if its stem happens to be "CV" or "untitled".
    # Preserve channel/revision suffixes used to distinguish one source's traces.
    matches = list(_FILE_ENDING.finditer(source))
    if matches:
        matched = matches[-1]
        stem = re.split(r"[/\\]", source[: matched.start()])[-1]
        label = (stem + source[matched.end() :]).strip()
        return label or None, method
    if source.casefold() in _UNNAMED or source.casefold() == method.casefold():
        return None, method
    return source, method


def _unique_labels(bases, methods):
    """Reserve named files; make automatically generated labels distinct."""
    reserved = {label for label in bases if label is not None}
    used = set()
    counts = {}
    duplicates = {}
    labels = []
    for base, method in zip(bases, methods, strict=True):
        if base is None:
            count = counts.get(method, 0) + 1
            while f"{method}-{count}" in reserved or f"{method}-{count}" in used:
                count += 1
            counts[method] = count
            label = f"{method}-{count}"
        else:
            label = base
            if base in used:
                count = duplicates.get(base, 1) + 1
                while f"{base} ({count})" in reserved or f"{base} ({count})" in used:
                    count += 1
                duplicates[base] = count
                label = f"{base} ({count})"
        used.add(label)
        labels.append(label)
    return labels


def wrap_label(label, width=38):
    """Wrap complete long labels, preferring natural filename separators."""
    lines, start = [], 0
    while start < len(label):
        stop, size, split = start, 0, None
        while stop < len(label):
            char = label[stop]
            weight = 2 if ord(char) > 255 else 1
            if size + weight > width and stop > start:
                break
            size += weight
            stop += 1
            if char in " -_/·" and size >= width * 0.5:
                split = stop
        if stop < len(label) and split is not None:
            stop = split
        lines.append(label[start:stop])
        start = stop
    return "\n".join(lines)


def traces(cfg, rows, colors):
    from voltlab.data.bench import channels, phase_level

    short = channels(rows)
    phases = set()
    bases, methods, line_styles = [], [], []
    for i, (name, *_) in enumerate(rows):
        label, method = _legend_identity(name)
        rate = getattr(name, "scan", None)
        if (
            cfg.get("legendLabels") == "rate"
            and isinstance(rate, Real)
            and not isinstance(rate, bool)
            and math.isfinite(rate)
            and rate > 0
        ):
            label = f"{rate:g} mV/s"
        automatic = ""
        if short:
            label = short[i]
            mv = phase_level(name)
            if mv is not None:
                label += f" ({mv:+g} mV)"
                if mv in phases:
                    automatic = "dashed"
                phases.add(mv)
        # A user name ending in " fit" carries no analysis semantics.
        if hasattr(rows, "fitted_label"):
            label = rows.fitted_label(i) or label
        bases.append(label)
        methods.append(method)
        line_styles.append(automatic)

    labels = _unique_labels(bases, methods)
    edits = custom(cfg.get("series"))
    counts = {}
    details = []
    for i, (name, *_) in enumerate(rows):
        source = str(name)
        which = counts.get(source, 0)
        counts[source] = which + 1
        item = edits.get((source, which), {})
        label = labels[i]
        alias = item.get("alias", "")
        shown = alias or label
        # Matplotlib otherwise drops an underscore-prefixed named file.
        if shown.startswith("_"):
            shown = "\u200b" + shown
        details.append(
            dict(
                name=source,
                which=which,
                defaultLabel=label,
                alias=alias,
                label=shown,
                line=item.get("line", ""),
                automatic=line_styles[i],
                marker=item.get("marker", ""),
                color=item.get("color") or to_hex(colors[i]),
                defaultColor=to_hex(colors[i]),
            )
        )
    return details


def draw_line(ax, x, y, trace, marker, scatter):
    style = trace["line"] or trace.get("automatic", "")
    line = LINES[style] if style else "none" if scatter else "-"
    point = MARKS[trace["marker"]] if trace["marker"] else "o" if marker or line == "none" else None
    ax.plot(x, y, color=trace["color"], label=wrap_label(trace["label"]), marker=point, linestyle=line)


def legend(ax, cfg, count, add):
    handles, labels = ax.get_legend_handles_labels()
    if not labels or cfg.get("legend") == "off" or (count < 2 and cfg.get("legend") != "on"):
        return
    size = max(sum(2 if ord(c) > 255 else 1 for c in line) for s in labels for line in s.split("\n"))
    cols = max(1, math.ceil(len(labels) / 7))
    from matplotlib import rcParams

    font = float(rcParams["legend.fontsize"])
    if len(labels) > 7 or size > 17:
        font = max(8, min(font, 650 / ((size + 5) * cols)))
    result = add(ax, ncols=cols, fontsize=font, loc=cfg.get("legendPos", "best"))
    for text in result.get_texts():
        text.set_parse_math(False)


def dib(value):
    import base64
    import io

    from PIL import Image

    if not isinstance(value, str) or len(value) > 24_000_000:
        raise ValueError("复制的图形过大，请使用文件导出")
    raw = base64.b64decode(value, validate=True)
    with Image.open(io.BytesIO(raw), formats=["PNG"]) as im:
        if im.width * im.height > 16_000_000:
            raise ValueError("复制的图形过大，请使用文件导出")
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "BMP")
    return buf.getvalue()[14:]


def clipboard(value):
    import win32clipboard

    data = dib(value)
    win32clipboard.OpenClipboard()
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32clipboard.CF_DIB, data)
    finally:
        win32clipboard.CloseClipboard()
