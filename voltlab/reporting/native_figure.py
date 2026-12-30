"""Describe supported, already-rendered XY artists without redrawing their data.

The publication renderer remains the authority for data order, gaps, units,
limits and appearance. Unsupported artists fail explicitly before file export.
"""

import math

import numpy as np
from matplotlib.colors import to_hex
from matplotlib.ticker import FixedLocator, MultipleLocator


def _text(artist):
    return dict(
        text=artist.get_text(),
        size=float(artist.get_fontsize()),
        bold=artist.get_fontweight() in ("bold", "heavy", "black", 700, 800, 900),
        color=to_hex(artist.get_color()),
    )


def capture(ax, divisor=1.0, *, allow_multicolumn=False):
    """Return independent arrays and plain values for native XY export.

    Multi-column capture is explicitly requested by the current single-graph
    export route or its verifier; other routes keep the original rejection.
    """
    if ax.name != "rectilinear" or not ax.axison:
        raise ValueError("此图型暂不支持原生 OPJU，请保留原始 VLT 并选择 PNG、SVG 或 PDF")
    if ax.collections or ax.patches or ax.images or ax.artists or ax.texts:
        raise ValueError("此图含填色、标注或特殊图形对象，原生 OPJU 尚未覆盖这些对象，请使用其他图形格式")
    if ax.get_xscale() not in ("linear", "log") or ax.get_yscale() != "linear":
        raise ValueError("此坐标类型暂不支持原生 OPJU")
    lines = []
    for artist in ax.lines:
        if not artist.get_visible():
            continue
        if artist.get_drawstyle() != "default":
            raise ValueError("此阶梯连线暂不支持原生 OPJU")
        points = np.column_stack(artist.get_data(orig=False))
        # This also handles horizontal reference lines expressed in axes units.
        if artist.get_transform() != ax.transData:
            points = ax.transData.inverted().transform(artist.get_transform().transform(points))
        points = np.asarray(points, dtype=np.float64).copy()
        if np.isinf(points).any() or not np.isfinite(points).all(axis=1).any():
            raise ValueError("原生图形曲线包含无效坐标")
        points[:, 0] /= divisor
        color = to_hex(artist.get_color())
        lines.append(
            dict(
                x=points[:, 0],
                y=points[:, 1],
                label=artist.get_label(),
                color=color,
                width=float(artist.get_linewidth()),
                line=artist.get_linestyle(),
                marker=str(artist.get_marker()),
                markerSize=float(artist.get_markersize()),
                markerFace=to_hex(artist.get_markerfacecolor(), keep_alpha=True),
                markerEdge=to_hex(artist.get_markeredgecolor(), keep_alpha=True),
                markerWidth=float(artist.get_markeredgewidth()),
                alpha=float(artist.get_alpha() if artist.get_alpha() is not None else 1),
            )
        )
    if not lines:
        raise ValueError("当前图中没有可导出的原生曲线")
    figure = ax.figure
    result = dict(
        schema=1,
        width=float(figure.get_figwidth() * 25.4),
        height=float(figure.get_figheight() * 25.4),
        box=list(ax.get_position().bounds),
        title=_text(ax.title),
        font=ax.xaxis.label.get_fontfamily()[0],
        lines=lines,
        legend=None,
    )
    for key, scale in (("x", divisor), ("y", 1.0)):
        axis = getattr(ax, key + "axis")
        limits = np.asarray(getattr(ax, "get_" + key + "lim")()) / scale
        ticks = np.asarray(axis.get_majorticklocs())
        lo, hi = sorted(limits * scale)
        ticks = ticks[(ticks >= lo - 1e-10 * (hi - lo)) & (ticks <= hi + 1e-10 * (hi - lo))]
        labels = [axis.get_major_formatter()(value, index) for index, value in enumerate(ticks)]
        sample = axis.get_major_ticks()[0]
        locator = axis.get_major_locator()
        if getattr(ax, "get_" + key + "scale")() == "log" and isinstance(locator, FixedLocator):
            # VoltLab's narrow log view uses arbitrary fixed ticks; the current
            # Origin event only establishes a logarithmic axis and its bounds.
            raise ValueError("窄范围对数轴的自定义刻度尚未通过 OPJU 验证，请重置范围或选择 PNG、SVG、PDF")
        if isinstance(locator, MultipleLocator):
            # Public ticks include neighbors outside a narrow manual viewport.
            locations = axis.get_majorticklocs()
            step = float(f"{(locations[1] - locations[0]) / scale:.14g}")
        else:
            step = None
        result[key] = dict(
            limits=limits.tolist(),
            logarithmic=getattr(ax, "get_" + key + "scale")() == "log",
            step=step,
            ticks=(ticks / scale).tolist(),
            tickLabels=labels,
            title=_text(axis.label),
            labelSize=float(sample.label1.get_fontsize()),
            tickDirection=sample.get_tickdir(),
            majorLength=float(sample.tick1line.get_markersize()),
            minorLength=float(axis.get_minor_ticks()[0].tick1line.get_markersize())
            if axis.get_minor_ticks()
            else 0.0,
            thickness=float(ax.spines["bottom" if key == "x" else "left"].get_linewidth()),
            grid=any(line.get_visible() for line in axis.get_gridlines()),
        )
    legend = ax.get_legend()
    if legend is not None and legend.get_visible():
        inverse = ax.transAxes.inverted()
        bounds = inverse.transform_bbox(legend.get_window_extent()).bounds
        columns = getattr(legend, "_ncols", None)
        if not isinstance(columns, int) or columns < 1:
            raise ValueError("无法确认当前图例栏数，暂不支持原生 OPJU")
        if columns > 1 and not allow_multicolumn:
            # Other export routes still use the original single-column template.
            raise ValueError("多栏图例尚未通过 OPJU 验证，请关闭图例或选择 PNG、SVG、PDF")
        result["legend"] = dict(
            labels=[text.get_text() for text in legend.get_texts()],
            size=float(legend.get_texts()[0].get_fontsize()),
            columns=columns,
            box=list(bounds),
        )
    if not all(math.isfinite(v) for v in (*result["box"], result["width"], result["height"])):
        raise ValueError("原生图形尺寸无效")
    return result
