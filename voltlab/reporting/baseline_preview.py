"""Display a baseline on one processed branch without mutating the active recipe."""

import base64

import numpy as np

from voltlab.analysis.core import number
from voltlab.analysis.processing import compute_baseline, derive, integer, slices
from voltlab.reporting.paper import chart, scale_current


class BaselineRows(list):
    pass


def preview(items, options, request):
    sources = derive(items, options)
    trace = integer(request, "trace", 0, 0, len(sources) - 1)
    name, (kind, x, y, _) = sources[trace]
    if kind == "Z":
        raise ValueError("不对复阻抗数据拟合基线")
    step = request["step"]
    if step.get("op") not in ("line", "drawLine", "baseline"):
        raise ValueError("未知基线预览方式")
    parts = slices(name, kind, x)
    segment = integer(step, "segment", 0, 0, len(parts))
    part = segment or integer(request, "part", 1, 1, len(parts))
    s = parts[part - 1]
    x, y = x[s], y[s]
    if len(x) < 2:
        raise ValueError("当前段采样点不足")
    shift = number(options, "shift") if kind in ("E", "ZE") else 0.0
    z = x + shift
    xlabel = (
        "Potential (V vs. RHE)" if kind in ("E", "ZE") else "Point" if kind == "index" else "Time (s)"
    )
    ylabel = {
        "E": "Current (A)",
        "t": "Current (A)",
        "index": "Current (A)",
        "V": "Potential (V, raw ref)",
        "C": "Charge (C)",
        "U": "Voltage (V)",
        "Q": "Δf (Hz)",
        "ZE": "Z (Ω)",
        "ZT": "Z (Ω)",
    }[kind]
    required = {
        "baseline": ("ignore",),
        "line": ("left", "right"),
        "drawLine": ("left", "right", "startY", "endY"),
    }[step["op"]]
    result = None
    error = ""
    if all(str(step.get(k, "")).strip() for k in required):
        try:
            result = compute_baseline(x, y, kind, step, options)
        except ValueError as exc:
            error = str(exc)
    view = request.get("view", "compare") if result is not None else "input"
    lines = [("Input", z, y, None)]
    if view == "compare":
        lines.append(("Baseline", z, result.values, None))
    elif view == "difference":
        lines = [("Difference", z, result.difference, None)]
    elif view == "baseline":
        lines = [("Baseline", z, result.values, None)]
    elif view != "input":
        raise ValueError("未知预览图型")
    cfg = dict(unit="auto", chargeUnit="auto", legend="off")
    labels, data, _ = scale_current(((xlabel, ylabel), lines, []), cfg)
    gain = {
        "auto": 1.0,
        "A": 1.0,
        "mA": 1.0e3,
        "µA": 1.0e6,
        "nA": 1.0e9,
        "pA": 1.0e12,
        "C": 1.0,
        "mC": 1.0e3,
        "µC": 1.0e6,
        "nC": 1.0e9,
        "pC": 1.0e12,
    }[cfg["chargeUnit"] if kind == "C" else cfg["unit"]]
    rows = BaselineRows(data)
    rows.baseline = result
    rows.operation = step["op"]
    geometry = {}
    image = chart((labels, rows, []), "svg", cfg, geometry=geometry)
    used = int(result.included.sum()) if result is not None else 0
    return dict(
        svg=base64.b64encode(image).decode(),
        axes=geometry,
        count=len(x),
        used=used,
        ready=result is not None,
        error=error,
        names=[str(n) for n, _ in sources],
        part=part,
        segments=len(parts),
        shift=shift,
        gain=gain,
        labels=labels,
        domain=[float(min(z)), float(max(z))],
        view=view,
        trace=trace,
    )


def plot(ax, rows, i, x, y, label):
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
