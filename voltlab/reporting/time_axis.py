"""Time tick/display units, independent of the canonical seconds coordinates."""

import math
import re
from dataclasses import dataclass

import numpy as np

TIME_LABEL = "Time (s)"
SECONDS = {"s": 1.0, "min": 60.0, "h": 3600.0}


@dataclass(frozen=True)
class Axis:
    unit: str

    @property
    def divisor(self):
        return SECONDS[self.unit]

    @property
    def label(self):
        return f"Time ({self.unit})"

    def title(self, custom):
        if not custom:
            return self.label
        # A custom title supplies a name, not an independent unit override.
        # Replace an existing time-unit suffix instead of labelling hours as seconds.
        stem = re.sub(
            r"\s*(?:\((?:s|sec|min|h|hr|ms|seconds?|minutes?|hours?)\)|\[(?:s|sec|min|h|hr|ms|seconds?|minutes?|hours?)\]|/\s*(?:s|sec|min|h|hr|ms|seconds?|minutes?|hours?))\s*$",
            "",
            custom,
            flags=re.I,
        ).rstrip()
        return f"{stem or 'Time'} ({self.unit})"


def fixed_time_end(result):
    """Return a validated planned end only for known one-based, fixed-clock data.

    Shared with live X range selection. A variable-length channel, transformed
    coordinate, missing plan or disagreeing time series has no predicted end.
    """
    labels, rows, _ = result
    if labels[0] != TIME_LABEL or len(rows) != 1:
        return None
    name, x, _, _ = rows[0]
    meta = getattr(name, "metadata", None) or {}
    if meta.get("格式") not in ("VoltLab USB", "VoltLab 接收记录 VLRX/1"):
        return None
    if meta.get("方法") not in ("i-t", "OCPT", "ECN"):
        return None
    points, dt = meta.get("计划点数"), meta.get("采样间隔 / s")
    if (
        type(points) is not int
        or not len(x) <= points <= 5_000_000
        or type(dt) not in (float, int)
        or not np.isfinite(dt)
        or dt <= 0
        or meta.get("有效点数") != len(x)
        or len(x) < 2
    ):
        return None
    end = points * dt
    if (
        not np.isfinite(end)
        or not np.isclose(x[0], dt, rtol=1e-5, atol=0)
        or not np.isclose(x[-1], len(x) * dt, rtol=1e-3, atol=0)
        or x[-1] > end
    ):
        return None
    return float(end)


def unit_for_extent(extent):
    return "h" if extent >= 3600 else "min" if extent >= 60 else "s"


def choose(result, settings=None, *, extent=None):
    labels, rows, _ = result
    if labels[0] != TIME_LABEL:
        return None
    requested = (settings or {}).get("timeUnit", "auto")
    if isinstance(requested, str) and requested in SECONDS:
        return Axis(requested)
    if requested != "auto":
        raise ValueError("不支持的时间显示单位")
    magnitude = max((float(np.max(np.abs(row[1]))) for row in rows), default=0.0)
    if extent is not None:
        magnitude = max(magnitude, abs(extent))
    elif len(rows) == 1:
        meta = getattr(rows[0][0], "metadata", None) or {}
        if meta.get("接收状态") in ("正在接收", "等待数据", "采集中"):
            end = fixed_time_end(result)
            if end is not None:
                magnitude = max(magnitude, end)
    if not math.isfinite(magnitude):
        raise ValueError("时间坐标中有非有限值")
    return Axis(unit_for_extent(magnitude))


def planned_extent(result, bounds):
    """Recognise the exact live plan, not arbitrary padded or manually zoomed bounds."""
    if bounds is None:
        return None
    end = fixed_time_end(result)
    if end is not None and tuple(bounds[0][:2]) == (0.0, end):
        return end
    return None


def display_table(result, settings=None, *, axis=None):
    """Only numeric presentation tables use the chosen display time unit.

    Do not return this view to analysis, capture, selection, cursor anchoring or
    integration. All of those consume original seconds.
    """
    axis = axis or choose(result, settings)
    if axis is None or axis.divisor == 1:
        return result
    labels, rows, notes = result
    return (
        (axis.label, labels[1]),
        [(name, x / axis.divisor, y, f) for name, x, y, f in rows],
        notes,
    )
