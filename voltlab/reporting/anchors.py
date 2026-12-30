"""Rebase only demonstrably identical sampling rows across presentation changes."""

from copy import deepcopy

import numpy as np

from voltlab.reporting.annotations import parse
from voltlab.workflow.pipeline import prepare

# These may alter the displayed coordinates, but do not change the source
# selection or branch. Everything else must remain identical.
_SCALE = {"basis", "ref", "shift", "area", "conditionMode", "currentSign", "conditionsFrom"}
_OTHER = {"paper", "fromX", "toX", "currentRule"}


def _signature(options):
    return {k: v for k, v in options.items() if k not in _SCALE | _OTHER}


def _rows(items, options):
    o = deepcopy(options)
    o["paper"] = {k: v for k, v in o.get("paper", {}).items() if k != "annotations"}
    if o.get("mode") == "window":
        o.update(fromX="", toX="", relationship="curve")
    return prepare(items, o, preview=True)


def _coordinates(before, after):
    # The same branch/filter is required and the displayed row order must
    # match. Only direct raw data/window views are eligible (never fits).
    if len(before) != len(after) or any(
        str(a[0]) != str(b[0]) or len(a[1]) != len(b[1]) or len(a[2]) != len(b[2])
        for a, b in zip(before, after, strict=True)
    ):
        return None
    return list(zip(before, after, strict=True))


def _interval(pairs, bounds):
    values = []
    for (_, x, _, _), (_, new_x, _, _) in pairs:
        if len(x) < 2 or not np.isfinite(x).all() or not np.isfinite(new_x).all():
            return None
        # Identical axes need no interpolation (time sequences included).
        if np.array_equal(x, new_x):
            values.append(bounds)
            continue
        if x[-1] < x[0]:
            x, new_x = x[::-1], new_x[::-1]
        if np.any(np.diff(x) <= 0) or np.any(np.diff(new_x) <= 0):
            return None
        if min(bounds) < x[0] - 1e-12 or max(bounds) > x[-1] + 1e-12:
            return None
        # Interpolated endpoints retain their fractional sample position,
        # including a subsequently corrected displayed potential.
        values.append(list(map(float, np.interp(bounds, x, new_x))))
    if not values or not all(np.allclose(v, values[0], rtol=1e-10, atol=1e-12) for v in values):
        return None
    return values[0]


def rebase(items, before, after):
    """Return a display-coordinate migration; never mutate either input."""
    if (
        _signature(before) != _signature(after)
        or before.get("mode", "raw") not in ("raw", "window")
        or before.get("recipe")
    ):
        return {}
    window = before.get("mode") == "window" and all(
        before.get(k) not in ("", None) and before[k] == after.get(k) for k in ("fromX", "toX")
    )
    layer = (
        parse(before.get("paper", {}).get("annotations"))
        if before.get("relationship", "curve") == "curve"
        else None
    )
    if not window and not (layer and any("point" in m for m in layer["items"])):
        return {}
    old, new = _rows(items, before), _rows(items, after)
    pairs = _coordinates(old[1], new[1])
    result = {}
    if window:
        bounds = [float(before[k]) for k in ("fromX", "toX")]
        if not np.isfinite(bounds).all() or bounds[0] >= bounds[1]:
            return {}
        interval = _interval(pairs, bounds) if pairs else None
        if interval is None:
            # Explicitly clear a range that cannot represent one physical
            # interval on all selected curves, rather than reuse stale volts.
            result["window"] = ["", ""]
            result["windowCleared"] = True
        elif interval != bounds:
            result["window"] = interval
    if layer and pairs and layer["labels"] == list(old[0]):
        marks = []
        for i, mark in enumerate(layer["items"]):
            if "point" not in mark:
                continue
            line, sample = (j - 1 for j in mark["point"])
            if line >= len(pairs):
                continue
            (_, x, y, _), (_, new_x, new_y, _) = pairs[line]
            if sample >= len(x) or not np.allclose(
                [x[sample], y[sample]], [mark["x"], mark["y"]], rtol=1e-10, atol=1e-16
            ):
                continue
            if not np.isfinite([new_x[sample], new_y[sample]]).all():
                continue
            marks.append(dict(index=i, mark=dict(mark, x=float(new_x[sample]), y=float(new_y[sample]))))
        if marks:
            result["annotations"] = dict(labels=list(new[0]), moved=marks)
    return result
