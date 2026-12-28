"""Self-contained Matplotlib defaults for a machine without a shared style directory.

Personal workbench preferences are applied separately by appearance.configure().
"""

import matplotlib as mpl


def layout(w, h=208.41):
    return dict(
        pageWidthMm=w,
        pageHeightMm=h,
        plotMarginLeftMm=48.726,
        plotMarginRightMm=37.844,
        plotMarginTopMm=24.172,
        plotMarginBottomMm=34.628,
        plotWidthMm=w - 86.57,
        plotHeightMm=h - 58.8,
    )


PRESET = {"layouts": {"single": layout(272.29), "double": layout(522.31)}}
STYLE = dict(exportDpi=600, minorTicks=1)
PALETTE = (
    "#353b42",
    "#cc4739",
    "#2169b8",
    "#007665",
    "#8851b4",
    "#c88308",
    "#c34383",
    "#546ba2",
    "#277b95",
    "#598737",
    "#9e5038",
    "#4d3891",
)


def curve_colors(count):
    return ["#16191c"] if count == 1 else [PALETTE[i % len(PALETTE)] for i in range(count)]


def chart_style(layout="single", *, figsize_mm=None):
    p = PRESET["layouts"][layout]
    w, h = p["pageWidthMm"], p["pageHeightMm"]
    fw, fh = figsize_mm or (w, h)
    return mpl.rc_context(
        {
            "figure.figsize": (fw / 25.4, fh / 25.4),
            "figure.subplot.left": p["plotMarginLeftMm"] / w,
            "figure.subplot.right": 1 - p["plotMarginRightMm"] / w,
            "figure.subplot.top": 1 - p["plotMarginTopMm"] / h,
            "figure.subplot.bottom": p["plotMarginBottomMm"] / h,
            "font.family": ["Arial", "Microsoft YaHei", "DejaVu Sans"],
            "figure.facecolor": "white",
            "axes.facecolor": "white",
            "savefig.facecolor": "white",
            "savefig.dpi": STYLE["exportDpi"],
            "axes.grid": False,
            "axes.linewidth": 1.5,
            "axes.labelsize": 22,
            "axes.labelpad": 2,
            "xtick.labelsize": 18,
            "ytick.labelsize": 18,
            "xtick.direction": "out",
            "ytick.direction": "out",
            "legend.frameon": False,
            "legend.fontsize": 22,
            "legend.handlelength": 1.2,
            "lines.linewidth": 3,
            "lines.markeredgewidth": 1.25,
            "lines.markersize": 6,
            "pdf.fonttype": 42,
            "svg.fonttype": "path",
        }
    )


def finish_axes(ax):
    if not ax.axison or ax.name != "rectilinear":
        return
    for spine in ax.spines.values():
        spine.set_visible(True)
        spine.set_linewidth(1.5)
    ax.tick_params(axis="both", which="major", length=7, width=1.5)
    ax.tick_params(axis="both", which="minor", length=3.5, width=1.2)


def add_legend(ax, **options):
    return ax.legend(**{"loc": "best", **options})
