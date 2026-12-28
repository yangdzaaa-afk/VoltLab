"""Plain-text figure annotations anchored to displayed data coordinates.

Offsets are fractions of the axes, so leader lines remain legible through zoom.
The saved anchor stays in the original displayed units. A changed pair of axis
labels disables the layer instead of silently reinterpreting measurements.
"""

import math
import re

from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.font_manager import FontProperties

from voltlab.reporting.appearance import plain

MAX_ITEMS = 32


def _number(mark, key, fallback=None, low=-1e100, high=1e100):
    value = mark.get(key, fallback)
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not low <= value <= high:
        raise ValueError("图中标注的坐标、偏移或字号无效")
    return float(value)


def parse(layer):
    if layer is None:
        return None
    if not isinstance(layer, dict):
        raise ValueError("图中标注格式无效")
    labels = layer.get("labels")
    if not (
        isinstance(labels, (list, tuple))
        and len(labels) == 2
        and all(isinstance(v, str) and len(v) <= 512 for v in labels)
    ):
        raise ValueError("标注缺少坐标单位")
    items = layer.get("items")
    if not isinstance(items, list) or len(items) > MAX_ITEMS:
        raise ValueError(f"每幅图最多标注 {MAX_ITEMS} 处")
    marks = []
    for entry in items:
        if not isinstance(entry, dict):
            raise ValueError("图中标注格式无效")
        text = plain(entry.get("text", ""), 60)
        color = entry.get("color", "#233849")
        if not text or not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
            raise ValueError("请填写标注文字并选择颜色")
        marks.append(
            dict(
                text=text,
                color=color,
                x=_number(entry, "x"),
                y=_number(entry, "y"),
                dx=_number(entry, "dx", 0, -1, 1),
                dy=_number(entry, "dy", 0, -1, 1),
                size=_number(entry, "size", 18, 10, 32),
            )
        )
        if "point" in entry:
            point = entry["point"]
            if (
                not isinstance(point, list)
                or len(point) != 2
                or any(type(i) is not int or i < 1 for i in point)
            ):
                raise ValueError("标注数据点编号无效")
            marks[-1]["point"] = point
    return {"labels": list(labels), "items": marks}


def _available(rows, mark):
    # A replay may not have reached this point. A refit can also change its coordinates.
    if "point" not in mark:
        return True
    line, sample = mark["point"]
    if line > len(rows):
        return False
    _, xs, ys, _ = rows[line - 1]
    return sample <= min(len(xs), len(ys)) and all(
        math.isclose(float(seq[sample - 1]), mark[axis], rel_tol=1e-10, abs_tol=1e-16)
        for seq, axis in ((xs, "x"), (ys, "y"))
    )


def _fraction(value, endpoints, logarithmic=False):
    start, end = endpoints
    if not min(start, end) <= value <= max(start, end):
        return None
    if logarithmic:
        value, start, end = map(math.log, (value, start, end))
    return (value - start) / (end - start)


def draw(ax, labels, rows, layer, geometry=None, scale=1.0):
    """Draw only visible anchors. Return normalized text bounds for pointer editing."""
    parsed = parse(layer)
    if not parsed or not parsed["items"]:
        return
    if parsed["labels"] != list(labels):
        if geometry is not None:
            geometry["annotationsHidden"] = True
        return
    ax.apply_aspect()
    box = ax.get_window_extent()
    renderer = RendererAgg(1, 1, ax.figure.dpi)
    boxes = []
    for index, mark in enumerate(parsed["items"]):
        if not _available(rows, mark):
            if geometry is not None:
                geometry.setdefault("waitingMarks", []).append(index)
            continue
        x, y = mark["x"], mark["y"]
        u = _fraction(x, ax.get_xlim(), ax.get_xscale() == "log")
        v = _fraction(y, ax.get_ylim(), ax.get_yscale() == "log")
        if u is None or v is None:
            continue
        size = mark["size"] * scale
        font = FontProperties(size=size)
        w, h, _ = renderer.get_text_width_height_descent(mark["text"], font, False)
        unit = ax.figure.dpi / 72
        # Fit unbroken sample names, including wide CJK characters, inside the frame.
        ratio = min(1.0, 0.92 * box.width / max(1, w), 0.86 * box.height / max(h, size * unit))
        size *= ratio
        width = min(0.98, w * ratio / box.width + 0.03)
        height = min(0.98, max(h * ratio, size * unit * 1.25) / box.height + 0.02)
        tx = max(width / 2, min(1 - width / 2, u + mark["dx"]))
        ty = max(height / 2, min(1 - height / 2, v + mark["dy"]))
        leader = None
        if (mark["dx"] or mark["dy"]) and (abs(tx - u) > width / 2 or abs(ty - v) > height / 2):
            leader = dict(
                arrowstyle="-|>",
                color=mark["color"],
                lw=1.15 * scale,
                shrinkA=3 * scale,
                shrinkB=1.2 * scale,
                mutation_scale=max(8 * scale, size * 0.78),
            )
        ax.annotate(
            mark["text"],
            xy=(x, y),
            xycoords="data",
            xytext=(tx, ty),
            textcoords="axes fraction",
            color=mark["color"],
            fontsize=size,
            ha="center",
            va="center",
            zorder=14,
            parse_math=False,
            annotation_clip=True,
            arrowprops=leader,
        )
        boxes.append(
            dict(
                index=index,
                x=float(tx),
                y=float(ty),
                w=float(width),
                h=float(height),
                u=float(u),
                v=float(v),
            )
        )
    if geometry is not None:
        geometry["markBoxes"] = boxes
