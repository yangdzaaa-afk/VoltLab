"""Draw analysis results onto existing axes without re-running calculations."""

import numpy as np


def corrosion(ax, trace, color, x, y, single_trace, label):
    shift = trace["shift"]
    for k, part in enumerate(np.split(np.arange(len(x)), np.asarray(trace["breaks"], int) + 1)):
        ax.plot(x[part], y[part], color=color, linewidth=1.9, label=label if k == 0 else None)
    eq = trace["eq"] + shift
    if single_trace:
        ax.axvline(eq, color="#798591", ls=":", linewidth=1.2, zorder=0)
    for key, c in [("a", "#b64326"), ("c", "#21679e")]:
        v = trace[key]
        if v:
            a, b = v["actual"]
            lo = min(a, b, trace["eq"])
            hi = max(a, b, trace["eq"])
            shade = c if single_trace else color
            if single_trace:
                ax.axvspan(a + shift, b + shift, color=shade, alpha=0.07, lw=0)
            ends = np.array([lo, hi])
            ax.plot(ends + shift, v["m"] * ends + v["b"], color=shade, ls="--", lw=1.6)
            ax.plot(
                np.array([a, b]) + shift,
                v["m"] * np.array([a, b]) + v["b"],
                color=shade,
                ls="none",
                marker="o",
                markersize=5,
                zorder=5,
                markeredgecolor="white",
            )


def simulation(ax, rows, i, x, y, color, label):
    tag = rows.cv_tags[i]
    if i == 0:
        for potential in rows.cv_windows:
            ax.axvline(potential, ls=":", color="#607785", linewidth=1.3)
        if tag == "residual":
            ax.axhline(0, ls="--", color="#607785", linewidth=1.3)
    if tag == "data":
        ax.plot(
            x,
            y,
            marker="o",
            markevery=max(1, len(y) // 130),
            mfc="none",
            ms=4.5,
            linestyle="none",
            color=color,
            label=label,
            markeredgewidth=1.15,
        )
    else:
        ax.plot(
            x,
            y,
            color=color,
            label=label,
            lw=1.8 if tag == "model" else 2,
            ls="--" if tag == "dashed" else "-",
        )


def peak_marker(ax, rows, v, y, color, **options):
    # The native solid symbol follows the edge colour after Origin's -cse.
    # Use a single ink for all copies of the editable (unshaded) view.
    edge = color if getattr(rows, "peak_outline", False) else "white"
    ax.plot(v, y, "o", color=color, markeredgecolor=edge, **options)


def manual(ax, rows, colors):
    for rec in rows.manual:
        color = colors[rec["trace"]]
        for a, b in rec["lines"]:
            ax.plot(a, b, marker="s", markersize=5.8, lw=1.8, zorder=6, color="#0c8272")
        if "v" not in rec:
            continue
        v, y, j, base, top = rec["v"], rec["y"], rec["j"], rec["base"], rec["top"]
        if top is None:
            stop = j + 1 if rec["diff"] else len(v)
            if not getattr(rows, "peak_outline", False):
                ax.fill_between(
                    v[:stop],
                    y[:stop],
                    base[:stop],
                    where=(y[:stop] - base[:stop]) * rec["peak"] > 0,
                    color=color,
                    alpha=0.12,
                    interpolate=True,
                )
            k = rec["half"]
            ax.plot(
                v[k],
                y[k],
                marker="o",
                color=color,
                linestyle="none",
                markerfacecolor="white",
                markeredgewidth=1.4,
                markeredgecolor=color,
                markersize=7,
                zorder=6,
            )
        else:
            for line in (base, top):
                ax.plot(v, line, ls="--", lw=1.5, color="#0c8272")
        ax.plot([v[j], v[j]], [base[j], base[j] + rec["peak"]], color=color, linewidth=2, zorder=6)
        peak_marker(ax, rows, v[j], y[j], color, markersize=8, zorder=6)


def baseline(ax, rows, i, x, y, label):
    fit = rows.baseline
    if label == "Baseline":
        if rows.operation == "drawLine":
            show = fit.included
            ax.plot(x[show], y[show], color="#c6482a", linewidth=2.0, linestyle="--", zorder=4)
        else:
            ax.plot(x, y, color="#c6482a", linewidth=2.0, linestyle="--", zorder=4)
        if fit is not None and fit.anchors is not None:
            idx = fit.anchors[fit.included[fit.anchors]]
            ax.plot(x[idx], y[idx], "o", color="#c6482a", markeredgecolor="white", zorder=5)
        return
    ax.plot(x, y, color="#175c97" if label == "Input" else "#05695e", linewidth=2.2)
    if label == "Difference":
        ax.axhline(0.0, color="#8396a0", linewidth=1.0, linestyle="--")
    if fit is not None and rows.operation == "baseline":
        # A point at a window boundary is retained by both CHI algorithms.
        keep = np.flatnonzero(fit.included)
        subset = keep[:: max(1, len(keep) // 240)]
        ax.plot(
            x[subset],
            y[subset],
            "o",
            color="#175c97" if label == "Input" else "#05695e",
            markersize=4.0,
            zorder=3,
        )
        edges = np.flatnonzero(np.diff(np.r_[0, ~fit.included, 0]))
        for start, stop in edges.reshape(-1, 2):
            ax.axvspan(
                min(x[start], x[stop - 1]),
                max(x[start], x[stop - 1]),
                color="#b66e12",
                alpha=0.10,
                zorder=0,
            )
