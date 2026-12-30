"""Compare heterogeneous experiment channels in aligned, independently labelled panels."""

import base64
import io
import math
import re
from collections import defaultdict
from dataclasses import dataclass

import numpy as np
from matplotlib.backends.backend_pdf import PdfPages
from matplotlib.figure import Figure

from voltlab.data.units import charge_unit, voltage_unit
from voltlab.reporting import appearance, time_axis
from voltlab.reporting.paper import (
    PRESET,
    STYLE,
    chart,
    chart_style,
    curve_colors,
    get_bounds,
)


@dataclass
class Panel:
    title: str
    data: tuple
    style: dict
    bounds: list
    source: str
    shift: str
    fixed_axes: tuple[str, ...] = ()


def common_current(items, area):
    peak = max(
        (float(np.max(np.abs(data[2]))) for _, data in items if data[0] in ("E", "t", "index")),
        default=0.0,
    )
    if area:
        a = float(area)
        if not math.isfinite(a) or a <= 0:
            raise ValueError("面积必须为正")
        peak /= a
    return (
        "mA"
        if peak >= 0.001 or peak == 0
        else "µA"
        if peak >= 1.0e-6
        else "nA"
        if peak >= 1.0e-9
        else "pA"
    )


def panel_data(config, items, prepare):
    panels = config["entries"]
    if not 1 <= len(panels) <= 120:
        raise ValueError("请选择 1 到 120 幅分图")
    if any(type(v["id"]) != int or not 0 <= v["id"] < len(items) for v in panels):
        raise ValueError("数据已变化，请重新选择分图")
    shared = config.get("share", "none")
    if shared not in ("none", "both", "x", "y"):
        raise ValueError("未知的共用坐标范围")
    cfg = config.get("style", {})
    base = appearance.preferences(cfg)
    base.update(layout="single", legend="off", series=cfg.get("series", ""))
    if base.get("unit", "auto") == "auto" and shared in ("y", "both"):
        base["unit"] = common_current([items[v["id"]] for v in panels], config.get("area"))
    if base.get("chargeUnit", "auto") == "auto" and shared in ("y", "both"):
        peak = max(
            (float(np.max(np.abs(items[v["id"]][1][2]))) for v in panels if items[v["id"]][1][0] == "C"),
            default=0.0,
        )
        base["chargeUnit"] = charge_unit(peak)
    if base.get("voltageUnit", "auto") == "auto" and shared in ("y", "both"):
        peak = max(
            (float(np.max(np.abs(items[v["id"]][1][2]))) for v in panels if items[v["id"]][1][0] == "U"),
            default=0.0,
        )
        base["voltageUnit"] = voltage_unit(peak)
    output = []
    grouped = defaultdict(list)
    palette = curve_colors(len(panels))
    for i, entry in enumerate(panels):
        source = items[entry["id"]]
        name, raw = source
        mode = entry.get("mode", "raw")
        kind = raw[0]
        if mode != "raw" and (kind != "Z" or mode not in ("bode", "phase", "negative")):
            raise ValueError("只有频域阻抗谱可选 Bode 视图")
        settings = dict(base)
        o = dict(mode=mode, paper=settings)
        if kind in ("t", "E"):
            o["area"] = config.get("area", "")
        if kind in ("E", "V", "ZE"):
            basis = entry.get("basis", config.get("basis", "raw"))
            if basis in ("raw", "rhe"):
                o.update(basis=basis, ref=config.get("ref"))
                if basis == "raw" and not o["ref"]:
                    raise ValueError("请先设置参比条件")
            elif basis == "offset":
                offset = float(entry["offset"])
                if not math.isfinite(offset) or abs(offset) > 5:
                    raise ValueError("单图参比偏移需为 ±5 V 内的有限数值")
                o.update(shift=str(offset))
            elif basis != "original":
                raise ValueError("未知的参比标度")
        try:
            result = prepare([source], o)
        except (ValueError, ArithmeticError) as exc:
            raise ValueError(f"第 {i + 1} 幅分图 · {exc}") from exc
        title = appearance.plain(entry.get("title", ""), 52)
        if not title:
            label = re.sub(r"(?i)\.(txt|csv|bin)(?= |$)", "", str(name)).strip()
            title = label[:44] + ({"bode": " · |Z|", "phase": " · φ", "negative": " · −φ"}.get(mode, ""))
        if config.get("number", True):
            code = chr(97 + i) if len(panels) <= 26 else str(i + 1)
            title = f"({code})  " + title
        if config.get("colors", True):
            trace = appearance.traces(settings, result[1], [palette[i]])[0]
            settings["series"] = [trace]
        else:
            settings["series"] = ""
        output.append(
            Panel(title, result, settings, get_bounds(result, settings), str(name), o.get("shift", ""))
        )
        for idx, axis in enumerate("xy"):
            if shared in (axis, "both"):
                grouped[idx, result[0][idx]].append(i)
    # Aggregate by actual physical axis and unit, never by index alone.
    for (idx, label), ids in grouped.items():
        if len(ids) < 2:
            continue
        lo = min(float(np.min(output[i].data[1][0][idx + 1])) for i in ids)
        hi = max(float(np.max(output[i].data[1][0][idx + 1])) for i in ids)
        sample = np.array([lo, hi], float)
        temp = [[None, np.array([1.0, 2.0]), np.array([1.0, 2.0]), None]]
        temp[0][idx + 1] = sample
        common = (output[ids[0]].data[0], temp, [])
        style = None
        if idx == 0 and label == time_axis.TIME_LABEL:
            axis = time_axis.choose(common, output[ids[0]].style)
            style = dict(timeUnit=axis.unit)
            for i in ids:
                output[i].style.update(style)
        limits = get_bounds(common, style)[idx]
        for i in ids:
            output[i].bounds[idx] = limits
            # The Nyquist renderer may enlarge an otherwise too-flat axis.
            # An explicitly shared range is fixed; equal physical aspect is
            # achieved with the panel's drawing box instead.
            output[i].fixed_axes += ("xy"[idx],)
    return output


def draw(panels, cols, rows):
    layout = PRESET["layouts"]["single"]
    width = layout["pageWidthMm"]
    height = layout["pageHeightMm"]
    scale = min(295 / (width * cols), 295 / (height * rows), 0.85)
    size = width * cols * scale, height * rows * scale
    with chart_style(layout="single", figsize_mm=size):
        fig = Figure()
        for i, entry in enumerate(panels):
            # Keep the same margins and axis geometry as the single-figure preset.
            col = i % cols
            row = rows - 1 - i // cols
            rect = [
                (col + layout["plotMarginLeftMm"] / width) / cols,
                (row + layout["plotMarginBottomMm"] / height) / rows,
                layout["plotWidthMm"] / width / cols,
                layout["plotHeightMm"] / height / rows,
            ]
            chart(
                entry.data,
                None,
                entry.style,
                bounds=entry.bounds,
                caption=entry.title,
                panel=(fig, rect, scale),
                fixed_axes=entry.fixed_axes,
            )
        return fig


def export(data, cols, rows, fmt, page):
    per = cols * rows
    pages = math.ceil(len(data) / per)
    if not 0 <= page < pages:
        raise ValueError("页码超出范围")

    def render(i):
        panels = data[per * i : per * (i + 1)]
        return draw(panels, cols, rows if pages > 1 else math.ceil(len(panels) / cols))

    buf = io.BytesIO()
    # Backend-specific options (PDF font embedding, SVG text/paths,
    # facecolor) are consumed at save time, not at Figure construction.
    # Keep the same journal preset active as in the single-figure renderer.
    with chart_style(layout="single"):
        if fmt == "pdf":
            with PdfPages(buf) as pdf:
                for i in range(pages):
                    f = render(i)
                    pdf.savefig(f)
                    f.clear()
        elif fmt in ("svg", "png"):
            f = render(page)
            f.savefig(buf, format=fmt, dpi=STYLE["exportDpi"] if fmt == "png" else 160)
            f.clear()
        else:
            raise ValueError("请选择 PDF、SVG 或 PNG")
    return buf.getvalue()


def dispatch(config, items, prepare, save_as):
    cols, rows = map(int, config.get("grid", "2x2").split("x"))
    if cols not in (1, 2, 3) or rows not in (1, 2, 3) or cols * rows > 6:
        raise ValueError("每页最多 6 幅分图")
    data = panel_data(config, items, prepare)
    cols = min(cols, len(data))
    page = int(config.get("page", 0))
    fmt = config.get("format", "preview")
    raw = export(data, cols, rows, "svg" if fmt == "preview" else fmt, page)
    if fmt == "preview":
        return dict(
            image=base64.b64encode(raw).decode(),
            pages=math.ceil(len(data) / (cols * rows)),
            details=[dict(labels=p.data[0], title=p.title, source=p.source, shift=p.shift) for p in data],
        )
    return save_as("VoltLab-panels." + fmt, raw)
