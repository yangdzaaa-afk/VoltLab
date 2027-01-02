"""One publication renderer for streamed snapshots, final views and downloads."""

import io
import math
import sys
from decimal import Decimal
from pathlib import Path

import numpy as np
from matplotlib.figure import Figure
from matplotlib.ticker import (
    AutoMinorLocator,
    FixedLocator,
    FuncFormatter,
    MultipleLocator,
    NullFormatter,
)

from voltlab.data import phases
from voltlab.reporting import annotations, appearance, layers, time_axis

preset_dir = Path.home() / ".codex/chart-presets"
if getattr(sys, "frozen", False):
    use_shared = (Path(sys._MEIPASS) / "electrodesk.json").is_file()
else:
    use_shared = all((preset_dir / n).is_file() for n in ("matplotlib_style.py", "electrodesk.json"))
    if use_shared and str(preset_dir) not in sys.path:
        sys.path.append(str(preset_dir))
if use_shared:
    from matplotlib_style import PRESET as PRESET
    from matplotlib_style import STYLE, add_legend, chart_style, curve_colors, finish_axes
else:
    from voltlab.reporting.portable_plot import (
        PRESET as PRESET,
    )
    from voltlab.reporting.portable_plot import (
        STYLE,
        add_legend,
        chart_style,
        curve_colors,
        finish_axes,
    )


def nice_step(lo, hi):
    """Choose a power-of-ten multiple with about five major intervals."""
    target = (hi - lo) / 5
    power = 10 ** math.floor(math.log10(target))
    return min((power * i for i in (1, 2, 5, 10)), key=lambda v: abs(math.log(v / target)))


def flat_margin(center):
    # A constant nonzero signal needs relative padding in its display unit,
    # not a fixed 0.05 A/V/C floor. Zero alone has no measurable scale.
    return abs(center) * 0.05 if center else 0.05


def limits(lo, hi, step=None):
    if not math.isfinite(lo) or not math.isfinite(hi):
        raise ValueError("坐标中有非有限值")
    if step is not None and (not math.isfinite(step) or step < 0):
        raise ValueError("刻度间隔必须为正")
    if lo == hi:
        delta = flat_margin(lo)
        lo, hi = lo - delta, hi + delta
    step = step or nice_step(lo, hi)
    if not math.isfinite(step) or step <= 0 or (hi - lo) / step > 40:
        raise ValueError("请使用正刻度间距，每轴不超过 40 个主区间")
    start = math.floor(lo / step + 1e-9) * step
    end = math.ceil(hi / step - 1e-9) * step
    return start, end, step


def range_config(labels, cfg, geometry=None):
    cfg = cfg or {}
    tags = dict(zip("xy", labels))
    stale = {
        axis for axis, label in tags.items() if cfg.get("range" + axis.upper()) not in (None, "", label)
    }
    if stale:
        # An explicitly tagged, unchanged axis is still the same physical
        # coordinates. Untagged legacy ranges cannot safely be carried over
        # when at least one quantity changes.
        stale.update(axis for axis in tags if not cfg.get("range" + axis.upper()))
        hidden = {axis + key for axis in stale for key in ("min", "max", "step", "Label")}
        if geometry is not None and any(cfg.get(k) not in (None, "") for k in hidden):
            geometry["rangeReset"] = True
            geometry["rangeResetAxes"] = sorted(stale)
        return {k: v for k, v in cfg.items() if k not in hidden}
    return cfg


def get_bounds(result, cfg=None, *, time_display=None):
    cfg = range_config(result[0], cfg)
    labels, rows, _ = result
    time_display = time_display or time_axis.choose(result, cfg)
    divisor = time_display.divisor if time_display else 1.0
    bounds = []
    for idx, key in enumerate(("x", "y"), 1):
        lo = min(float(np.min(r[idx])) for r in rows)
        hi = max(float(np.max(r[idx])) for r in rows)
        if getattr(rows, "line", None):
            data = rows.line[idx - 1]
            lo = min(lo, float(min(data)))
            hi = max(hi, float(max(data)))
        if idx == 2 and getattr(rows, "fit", None):
            m, b, _ = rows.fit
            ends = rows[0][1] * m + b
            lo = min(lo, min(ends))
            hi = max(hi, max(ends))
        if idx == 2 and getattr(rows, "tafel", None):
            for (_, x, _, _), (m, b, _) in zip(rows, rows.tafel, strict=True):
                ends = np.array([min(x), max(x)]) * m + b
                lo, hi = min(lo, min(ends)), max(hi, max(ends))
        if labels[idx - 1] == "Frequency (Hz)" and not getattr(rows, "linear_frequency", False):
            if not (0 < lo <= hi and math.isfinite(hi)):
                raise ValueError("对数频率轴需要有限正数")
            # BIN frequencies are float32 and can miss a power of ten by a few ulps.
            low = 10 ** math.floor(math.log10(lo) + 1e-7)
            high = max(low * 10, 10 ** math.ceil(math.log10(hi) - 1e-7))
            # Keep full endpoint markers visible without adding a whole
            # decade. Explicit zoom limits still take precedence in chart().
            gap = 10 ** (0.022 * (math.log10(high) - math.log10(low)))
            bounds.append((min(lo / gap, low), max(hi * gap, high), None))
        else:
            tick = float(cfg.get(key + "step") or 0)
            if cfg.get(key + "min", "") != "" and cfg.get(key + "max", "") != "":
                # A fine interval may be valid on a zoomed view, even if the data span is large.
                a, c = float(cfg[key + "min"]), float(cfg[key + "max"])
                if not a < c or not math.isfinite(c - a):
                    raise ValueError(key.upper() + " 轴上下限无效")
                step = tick or (
                    nice_step(0.0, (c - a) / divisor) * divisor
                    if key == "x" and divisor != 1
                    else nice_step(a, c)
                )
                bounds.append((a, c, step))
                continue
            if cfg.get(key + "min", "") != "" and float(cfg[key + "min"]) < hi:
                lo = float(cfg[key + "min"])
            if cfg.get(key + "max", "") != "" and float(cfg[key + "max"]) > lo:
                hi = float(cfg[key + "max"])
            if not tick and labels[idx - 1] in ("File index", "Point") and hi - lo < 5:
                tick = 1.0
            if not tick and key == "x" and divisor != 1 and lo < hi:
                tick = nice_step(0.0, (hi - lo) / divisor) * divisor
            left, right, step = limits(lo, hi, tick)
            # Leave clear space around a vertex without adding fractional tick labels.
            gap = 0.12 * step
            # Do not add a whole extra interval if the last point misses a
            # major tick by a few float32 ulps. Retain the actual extrema.
            if lo - left > 0.98 * step:
                left = lo
            if right - hi > 0.98 * step:
                right = hi
            if idx == 2 or lo:
                left = min(left, lo - gap)
            right = max(right, hi + gap)
            bounds.append((left, right, step))
    return bounds


def log_window(axis, low, high):
    # Decade-only locators leave a narrow zoom without labels.
    if high / low >= 100:
        return
    decade = math.floor(math.log10(low))
    ticks = [
        n * 10.0**i for i in range(decade, decade + 4) for n in (1, 2, 5) if low <= n * 10.0**i <= high
    ]
    if len(ticks) < 3:
        step = nice_step(low, high)
        first = math.ceil(low / step - 1.0e-9)
        ticks = [(first + i) * step for i in range(10) if low <= (first + i) * step <= high]
        while len(ticks) > 3 and math.log(ticks[1] / ticks[0]) / math.log(high / low) < 0.1:
            ticks = ticks[::2]
    axis.set_major_locator(FixedLocator(ticks))
    axis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:.10g}"))
    axis.set_minor_formatter(NullFormatter())


def set_ticks(axis, step, divisor=1.0):
    shown_step = step / divisor
    digits = max(0, -Decimal(str(float(f"{shown_step:.12g}"))).normalize().as_tuple().exponent)
    if divisor != 1:
        # Manually entered second ticks can become repeating fractions in
        # minutes/hours. Keep labels concise while still separating ticks.
        digits = min(digits, max(0, math.ceil(-math.log10(shown_step)) + 2))

    def fmt(value, _):
        if abs(value) < step * 1e-8:
            value = 0.0
        return f"{value / divisor:.{digits}f}".replace("-", "−")

    axis.set_major_locator(MultipleLocator(step))
    axis.set_major_formatter(FuncFormatter(fmt))
    axis.set_minor_locator(AutoMinorLocator(STYLE["minorTicks"] + 1))


def chart(
    result,
    ext,
    settings=None,
    bounds=None,
    geometry=None,
    *,
    pages=None,
    caption=None,
    panel=None,
    editing=False,
    fixed_axes=(),
    native=None,
    native_multicolumn=False,
    live_time=False,
):
    labels, rows, _ = result
    cfg = range_config(labels, settings, geometry)
    buf = io.BytesIO()
    layout = cfg.get("layout", "single")
    time_display = time_axis.choose(result, cfg, extent=time_axis.planned_extent(result, bounds))
    bounds = bounds or get_bounds(result, cfg, time_display=time_display)
    with chart_style(layout=layout):
        import matplotlib

        # Curve names and user axis titles are plain text. Preserve the preset's
        # Latin family and let the installed CJK face supply missing glyphs.
        matplotlib.rcParams["font.family"] = [*matplotlib.rcParams["font.family"], "Microsoft YaHei"]
        appearance.configure(matplotlib, cfg)
        scale = 1.0
        if panel is None:
            fig = Figure()
            if editing:
                # The draggable preview shares the paper renderer, with extra horizontal room
                # in the editor. Leave the preset and all saved image dimensions unchanged.
                fig.set_size_inches(319 / 25.4, 186 / 25.4)
                fig.subplots_adjust(left=0.145, right=0.952, top=0.946, bottom=0.16)
            if getattr(rows, "title", "") or caption or cfg.get("chartTitle"):
                fig.subplots_adjust(top=min(fig.subplotpars.top, 0.89))
            ax = fig.subplots()
        else:
            fig, rect, scale = panel
            for name in (
                "axes.labelsize",
                "legend.fontsize",
                "xtick.labelsize",
                "ytick.labelsize",
                "lines.linewidth",
                "lines.markersize",
                "lines.markeredgewidth",
                "xtick.major.size",
                "ytick.major.size",
                "xtick.minor.size",
                "ytick.minor.size",
                "xtick.major.pad",
                "ytick.major.pad",
                "axes.titlepad",
            ):
                matplotlib.rcParams[name] *= scale
            ax = fig.add_axes(rect)
        for idx, key in enumerate(("x", "y")):
            low, high, step = bounds[idx]
            divisor = time_display.divisor if key == "x" and time_display else 1.0
            if cfg.get(key + "min", "") != "":
                low = float(cfg[key + "min"])
            if cfg.get(key + "max", "") != "":
                high = float(cfg[key + "max"])
            if (
                low >= high
                or not math.isfinite(high - low)
                or high - low < 1.0e-12 * max(abs(low), abs(high))
            ):
                raise ValueError(key.upper() + " 轴上下限无效")
            if labels[idx] == "Frequency (Hz)" and not getattr(rows, "linear_frequency", False):
                if low <= 0:
                    raise ValueError("对数频率轴需要正数")
                getattr(ax, "set_" + key + "scale")("log")
                log_window(getattr(ax, key + "axis"), low, high)
            if step:
                if cfg.get(key + "step", "") and float(cfg[key + "step"]) <= 0:
                    raise ValueError("刻度间隔必须为正")
                if cfg.get(key + "step", "") != "":
                    step = float(cfg[key + "step"])
                elif cfg.get(key + "min", "") != "" or cfg.get(key + "max", "") != "":
                    step = (
                        nice_step(0.0, (high - low) / divisor) * divisor
                        if divisor != 1
                        else nice_step(low, high)
                    )
                if not math.isfinite(step) or step <= 0:
                    raise ValueError("刻度间隔必须为正")
                if (high - low) / step > 40:
                    raise ValueError("主刻度太密，请增加间隔")
                set_ticks(getattr(ax, key + "axis"), step, divisor)
            getattr(ax, "set_" + key + "lim")(low, high)
        if labels[0].startswith("Z′ (") and labels[1].startswith("−Z″ (") and cfg.get("aspect") != "auto":
            # Equal physical units. Keep very flat spectra readable and allow manual override.
            spans = [np.ptp(ax.get_xlim()), np.ptp(ax.get_ylim())]
            for i, key in enumerate(("x", "y")):
                if (
                    key not in fixed_axes
                    and spans[i] < 0.58 * spans[1 - i]
                    and not any(cfg.get(key + k) for k in ("min", "max", "step"))
                ):
                    lo, hi = getattr(ax, "get_" + key + "lim")()
                    gap = (0.58 * spans[1 - i] - spans[i]) / 2
                    if lo >= 0 and gap > lo:
                        lo, hi = 0.0, hi + 2 * gap - lo
                    else:
                        lo, hi = lo - gap, hi + gap
                    getattr(ax, "set_" + key + "lim")(lo, hi)
                    set_ticks(getattr(ax, key + "axis"), nice_step(lo, hi))
            ax.set_aspect("equal", adjustable="box")
        if cfg.get("xOrder") == "reverse":
            ax.invert_xaxis()
        if cfg.get("yOrder") == "reverse":
            ax.invert_yaxis()
        if cfg.get("grid", "off") != "off":
            ax.set_axisbelow(True)
            ax.grid(
                visible=True,
                axis=cfg["grid"],
                color="#a3b6c0",
                linewidth=0.85 * scale,
                alpha=0.48,
                linestyle="--",
            )
        if geometry is not None:
            geometry.update(
                box=list(ax.get_position().bounds),
                x=list(ax.get_xlim()),
                y=list(ax.get_ylim()),
                log=ax.get_xscale() == "log",
            )
        if geometry is not None and time_display:
            geometry["timeAxis"] = dict(
                unit=time_display.unit, divisor=time_display.divisor, label=time_display.label
            )
        if geometry is not None and hasattr(rows, "metrics"):
            geometry.update(warning=rows.warning, segments=rows.segments, fit=bool(rows.fit))
        traces = appearance.traces(cfg, rows, curve_colors(len(rows)))
        colors = [r["color"] for r in traces]
        if geometry is not None:
            geometry["colors"] = colors
            geometry["traces"] = traces
            geometry["managed"] = any(
                hasattr(rows, n) for n in ("cv", "corrosion", "styles", "tags")
            ) or bool(getattr(rows, "fit", None))
        for i, ((name, x, y, f), color) in enumerate(zip(rows, colors)):
            label = appearance.wrap_label(traces[i]["label"])
            bode = labels[0] == "Frequency (Hz)" and labels[1] in (
                "|Z| (Ω)",
                "Phase (°)",
                "−Phase angle (°)",
            )
            marker = cfg.get("points") == "on" or (
                cfg.get("points") != "off"
                and (f is not None or name in ("ΔI/2", "Δj/2") or (bode and len(x) <= 150))
            )
            if hasattr(rows, "baseline"):
                layers.baseline(ax, rows, i, x, y, name)
                continue
            if getattr(rows, "tafel", None):
                m, b, _ = rows.tafel[i]
                xx = np.array([min(x), max(x)])
                ax.plot(xx, xx * m + b, color=color, linewidth=1.8)
                appearance.draw_line(ax, x, y, traces[i], True, True)
                continue
            if hasattr(rows, "cv"):
                layers.simulation(ax, rows, i, x, y, color, label)
                continue
            if hasattr(rows, "corrosion"):
                layers.corrosion(ax, rows.corrosion[i], color, x, y, len(rows) == 1, label)
                continue
            if getattr(rows, "tags", None):
                tag = rows.tags[i]
                if i == 0 and getattr(rows, "line", None):
                    ax.plot(*rows.line, linewidth=2.2, color=color)
                if tag == "extension":
                    ax.plot(x, y, color=colors[0], ls="--", linewidth=1.8)
                    ax.plot(x[:1], y[:1], color=color, marker="x", markersize=9)
                elif tag in ("standards", "sample", "gaps"):
                    ax.plot(
                        x,
                        y,
                        marker="D" if tag == "sample" else "o",
                        color=color,
                        linestyle="none",
                        label=label,
                        markeredgecolor="white",
                        markeredgewidth=1.1,
                        markersize=9,
                    )
                    if tag == "sample":
                        for x1, y1 in zip(x[:10], y[:10]):
                            ax.vlines(x1, ax.get_ylim()[0], y1, color=color, linestyle=":", linewidth=1.2)
                else:
                    ax.plot(x, y, color=color, label=label, marker="o" if len(x) <= 150 else None)
                continue
            if getattr(rows, "styles", None):
                style = rows.styles[i]
                if style in ("prediction", "model"):
                    ax.plot(
                        x, y, color=color, label="Fit" if style == "prediction" else "Model", linewidth=2
                    )
                elif style == "excluded":
                    ax.plot(
                        x,
                        y,
                        color="#9da5ad",
                        label="Excluded",
                        linestyle="none",
                        marker="x",
                        markersize=6,
                    )
                elif style == "observed":
                    ax.plot(
                        x,
                        y,
                        color=color,
                        label=label,
                        linestyle="none",
                        marker="o",
                        markerfacecolor="none",
                        markeredgewidth=1.6,
                        markersize=6,
                        zorder=3,
                    )
                else:
                    if i == 0:
                        ax.axhline(0, color="#9ca3af", linewidth=1.2, linestyle="--")
                    ax.plot(
                        x, y, color=color, label="Re" if i % 2 == 0 else "Im", marker="o", markersize=4
                    )
                continue
            if hasattr(rows, "special"):
                if rows.fit:
                    m, b, _ = rows.fit
                    xx = np.array([min(x), max(x)])
                    ax.plot(xx, m * xx + b, color=color, linewidth=1.8, zorder=2)
                ax.plot(
                    x,
                    y,
                    marker="o",
                    markersize=6.2 if len(x) < 60 else 4.5,
                    color=color,
                    markerfacecolor="white",
                    markeredgewidth=1.45,
                    label=label,
                    zorder=3,
                    linestyle="none",
                )
                continue
            if getattr(rows, "fit", None):
                m, b, _ = rows.fit
                xx = np.array([min(x), max(x)])
                ax.plot(xx, m * xx + b, color=color, linewidth=1.8)
                ax.plot(x, y, marker="o", color=color, linestyle="none")
                continue
            if hasattr(rows, "peaks"):
                for v, w, base, j, sign, *upper in rows.peaks[i]:
                    if upper:
                        ax.plot(v[: j + 1], base[: j + 1], color=color, linestyle="--", linewidth=1.6)
                        ax.plot(v[j:], upper[0][j:], color=color, linestyle="--", linewidth=1.6)
                        ax.plot([v[j], v[j]], [base[j], upper[0][j]], color=color, linewidth=1.7)
                        layers.peak_marker(ax, rows, v[j], w[j], color, zorder=5)
                        continue
                    if not getattr(rows, "peak_outline", False):
                        ax.fill_between(
                            v,
                            w,
                            base,
                            where=(w - base) * sign >= 0,
                            interpolate=True,
                            color=color,
                            alpha=0.10,
                        )
                    ax.plot(v, base, color=color, linestyle="--", linewidth=1.6)
                    ax.plot([v[j], v[j]], [base[j], w[j]], color=color, linewidth=1.7)
                    layers.peak_marker(ax, rows, v[j], w[j], color, zorder=5)
            if getattr(rows, "overlay", None):
                v, w, base, j = rows.overlay[i]
                if base is not None:
                    if not getattr(rows, "peak_outline", False):
                        ax.fill_between(v, w, base, color=color, alpha=0.11)
                    ax.plot(v, base, color=color, linestyle="--", linewidth=1.6)
                    ax.plot([v[j], v[j]], [base[j], w[j]], color=color, linewidth=1.6)
                    layers.peak_marker(ax, rows, v[j], w[j], color, zorder=5)
                elif i == 0:
                    if not getattr(rows, "peak_outline", False):
                        ax.axvspan(v[0], v[-1], color="#197769", alpha=0.09)
                    for edge in (v[0], v[-1]):
                        ax.axvline(edge, color="#197769", linewidth=1.4, linestyle="--")
            if getattr(rows, "windows", None) and len(rows.windows) <= 32:
                for left, right in rows.windows:
                    ax.axvspan(left, right, color="#1a907f", alpha=0.14, zorder=0)
            if getattr(rows, "gaps", None):
                x, y = np.asarray(x), np.asarray(y)
                missing = np.zeros(len(x) - 1, dtype=bool)
                for left, right in rows.gaps:
                    missing |= (x[:-1] <= left) & (x[1:] >= right)
                    ax.axvspan(left, right, color="#a8b2b6", alpha=0.12, zorder=0)
                breaks = np.flatnonzero(missing) + 1
                x, y = np.insert(x, breaks, np.nan), np.insert(y, breaks, np.nan)
            cuts = phases.breaks(name, x)
            if len(cuts):
                # Use NaNs only in the renderer. Data tables, cursor indices
                # and exports retain the actual points and acquisition order.
                edges = np.r_[0, cuts, len(x)]
                singletons = edges[:-1][np.diff(edges) == 1]
                if len(singletons) and not marker and not traces[i]["marker"]:
                    ax.scatter(x[singletons], y[singletons], s=13, color=color, zorder=3)
                x, y = (
                    np.insert(np.asarray(x, float), cuts, np.nan),
                    np.insert(np.asarray(y, float), cuts, np.nan),
                )
            if (
                live_time
                and not marker
                and f is None
                and not len(cuts)
                and traces[i]["marker"] in ("", "off")
                and (traces[i]["line"] or traces[i].get("automatic", "")) in ("", "solid")
            ):
                original = len(x)
                x, y = time_axis.visible_path(x, y, ax.get_xlim())
                if geometry is not None and len(x) < original:
                    geometry["livePath"] = dict(received=original, drawn=len(x))
            appearance.draw_line(ax, x, y, traces[i], marker, name in ("ΔI/2", "Δj/2"))
            if getattr(rows, "focus", None):
                ax.lines[-1].set_alpha(0.30)
                if rows.focus[0] == i:
                    sl = rows.focus[1]
                    ax.plot(x[sl], y[sl], color=color, zorder=4)
            if name in ("ΔI/2", "Δj/2"):
                xx = np.array([min(x), max(x)])
                line = rows.display_fit[:2] if hasattr(rows, "display_fit") else np.polyfit(x, y, 1)
                ax.plot(xx, np.polyval(line, xx), color=color)
        if hasattr(rows, "ratio_threshold"):
            cutoff = rows.ratio_threshold
            ax.axhline(cutoff, color="#647982", linewidth=1.35, linestyle=(0, (5, 4)), zorder=1)
            for i, _, xhit, yhit in rows.ratio_hits:
                ax.plot(
                    [xhit],
                    [yhit],
                    marker="o",
                    linestyle="none",
                    markersize=10,
                    markeredgewidth=2.4,
                    markeredgecolor=colors[i],
                    markerfacecolor="white",
                    zorder=5,
                )
            if geometry is not None:
                geometry.update(ratioThreshold=cutoff, ratioHits=rows.ratio_hits)
        if hasattr(rows, "hand"):
            layers.manual(ax, rows, colors)
        xlabel = appearance.plain(cfg.get("xLabel", ""))
        ax.set_xlabel(
            time_display.title(xlabel) if time_display else xlabel or labels[0], parse_math=False
        )
        ax.set_ylabel(appearance.plain(cfg.get("yLabel", "")) or labels[1], parse_math=False)
        title = caption or appearance.plain(cfg.get("chartTitle", "")) or getattr(rows, "title", "")
        if title:
            size = sum(2 if ord(ch) > 255 else 1 for ch in title)
            ax.set_title(
                title[:60], fontsize=scale * max(11, min(25, 690 / max(1, size))), parse_math=False
            )
        if getattr(rows, "edge", None) is None:
            appearance.legend(ax, cfg, len(rows), add_legend)
        finish_axes(ax)
        annotations.draw(ax, labels, rows, cfg.get("annotations"), geometry, scale)
        if geometry is not None:
            geometry.pop("legendBox", None)
            geometry.pop("axisHits", None)

            # Read actual text/spine extents from the existing savefig draw.
            # The legend and axis hit regions use the same axes coordinates.
            def interaction_bounds(event):
                relative = ax.transAxes.inverted()

                def box(bbox):
                    bounds = [float(v) for v in relative.transform_bbox(bbox).bounds]
                    return bounds if all(math.isfinite(v) for v in bounds) else None

                def text_box(text):
                    if text.get_visible() and text.get_text():
                        return box(text.get_window_extent(event.renderer))
                    return None

                legend = ax.get_legend()
                if legend is not None:
                    geometry["legendBox"] = box(legend.get_window_extent(event.renderer))
                if not ax.axison or ax.name != "rectilinear":
                    return
                hits = {}
                for key, axis, side in (("x", ax.xaxis, "bottom"), ("y", ax.yaxis, "left")):
                    if not axis.get_visible():
                        continue
                    lo, hi = sorted(axis.get_view_interval())
                    pad = 4 * np.spacing(max(abs(lo), abs(hi)))
                    tick_boxes = []
                    for tick in (*axis.get_major_ticks(), *axis.get_minor_ticks()):
                        if tick.get_visible() and lo - pad <= tick.get_loc() <= hi + pad:
                            tick_boxes.extend(
                                b for label in (tick.label1, tick.label2) if (b := text_box(label))
                            )
                    if offset := text_box(axis.get_offset_text()):
                        tick_boxes.append(offset)
                    spine = ax.spines[side]
                    hits[key] = dict(
                        title=text_box(axis.label),
                        ticks=tick_boxes,
                        line=box(spine.get_path().transformed(spine.get_transform()).get_extents())
                        if spine.get_visible()
                        else None,
                    )
                geometry["axisHits"] = hits

            fig.canvas.mpl_connect("draw_event", interaction_bounds)
        if panel is not None:
            for spine in ax.spines.values():
                spine.set_linewidth(spine.get_linewidth() * scale)
            for axis in (ax.xaxis, ax.yaxis):
                for tick in [*axis.get_major_ticks(), *axis.get_minor_ticks()]:
                    for line in (tick.tick1line, tick.tick2line):
                        line.set_markeredgewidth(line.get_markeredgewidth() * scale)
            return ax
        if pages is not None:
            pages.savefig(fig, dpi=160)
        else:
            fig.savefig(buf, format=ext, dpi=STYLE["exportDpi"] if ext == "png" else 160)
        if native is not None:
            from voltlab.reporting.native_figure import capture

            if (
                (ax.collections or ax.patches)
                and getattr(rows, "metrics", None)
                and getattr(rows, "peak_outline", None) is False
            ):
                raise ValueError(
                    "此图含填色。请将“峰区显示”设为“线与标记”再导出可编辑 OPJU，或使用 PNG、SVG、PDF 保留填色。"
                )
            native.update(
                capture(
                    ax,
                    time_display.divisor if time_display else 1.0,
                    allow_multicolumn=native_multicolumn,
                )
            )
    return buf.getvalue()
