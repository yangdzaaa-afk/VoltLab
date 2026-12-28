"""Display a baseline on one processed branch without mutating the active recipe."""

import base64

from voltlab.analysis.core import number
from voltlab.analysis.processing import compute_baseline, derive, integer, slices
from voltlab.data.bench import internal
from voltlab.data.units import display_gain, impedance_axis, scale_current
from voltlab.reporting.paper import chart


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
        ("Applied potential (V)" if internal(items[0][0]) else "Potential (V vs. RHE)")
        if kind in ("E", "ZE")
        else "Point"
        if kind == "index"
        else "Time (s)"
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
    if kind in ("ZE", "ZT"):
        ylabel = impedance_axis([sources[trace][0]])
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
    gain = display_gain(kind, cfg)
    rows = BaselineRows(data)
    rows.baseline = result
    rows.operation = step["op"]
    geometry = {}
    image = chart((labels, rows, []), "svg", cfg, geometry=geometry, editing=True)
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
