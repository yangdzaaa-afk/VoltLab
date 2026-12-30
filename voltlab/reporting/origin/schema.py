"""Versioned worksheet layout consumed by the fixed, attached project event."""

FIELDS = (
    "schema",
    "rendered",
    "curves",
    "width",
    "height",
    "left",
    "bottom",
    "plotWidth",
    "plotHeight",
    "xmin",
    "xmax",
    "xreverse",
    "xlog",
    "xstep",
    "ymin",
    "ymax",
    "yreverse",
    "ystep",
    "font",
    "xtickSize",
    "ytickSize",
    "xtitleSize",
    "ytitleSize",
    "xthickness",
    "ythickness",
    "xticks",
    "yticks",
    "xmajorLength",
    "ymajorLength",
    "xminorLength",
    "yminorLength",
    "xgrid",
    "ygrid",
    "legend",
    "legendSize",
    "legendLeft",
    "legendBottom",
    "legendWidth",
    "legendHeight",
    "titleSize",
    "xdecimals",
    "ydecimals",
    "xfirst",
    "yfirst",
    "hasTitle",
    "legendColumns",
)
ROWS = {name: index for index, name in enumerate(FIELDS, 1)}
STRINGS = ("font", "xlabel", "ylabel", "title", "legend")
CURVES = (
    "x",
    "y",
    "type",
    "line",
    "color",
    "width",
    "marker",
    "interior",
    "size",
    "edge",
    "face",
    "edgeWidth",
    "transparency",
)
MARKERS = {"None": 0, "none": 0, "": 0, " ": 0, "s": 1, "o": 2, "^": 3, "D": 5, "v": 4, "x": 7, "+": 6}
LINES = {"-": 1, "--": 2, ":": 3, "-.": 4, "None": -1, "none": -1, "": -1, " ": -1}
FONTS = ("Arial", "Times New Roman", "Calibri", "Microsoft YaHei")
MISSING = -1.23456789e-300


def color(value):
    """Origin's explicit RGB color encoding, independent of its current palette."""
    value = value.removeprefix("#")
    return 0x1000000 + int(value[:2], 16) + (int(value[2:4], 16) << 8) + (int(value[4:6], 16) << 16)


def curve_style(line, index):
    if line["line"] not in LINES or line["marker"] not in MARKERS:
        raise ValueError("此连线或数据点符号尚未通过原生 OPJU 验证，请选择普通实线、虚线及常用符号")
    style, marker = LINES[line["line"]], MARKERS[line["marker"]]
    face = line["markerFace"]
    return [
        index * 2 + 1,
        index * 2 + 2,
        201 if style < 0 else 202 if marker else 200,
        max(0, style),
        color(line["color"]),
        line["width"],
        marker,
        1 if face.endswith("00") or face == "#ffffffff" and line["markerEdge"] != face else 0,
        line["markerSize"],
        color(line["markerEdge"]),
        color(face),
        line["markerWidth"],
        (1 - line["alpha"]) * 100,
    ]
