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
    if meta.get("格式") == "VoltLab 样品 USB":
        # SampleStream keeps the method on the trace. A charge cutoff
        # makes the duration a ceiling, not a predicted final time.
        plan = meta.get("实验方案")
        fields = plan.get("fields") if isinstance(plan, dict) else None
        technique = getattr(name, "technique", None)
        if (
            not isinstance(plan, dict)
            or technique not in ("i-t", "OCPT", "ECN")
            or plan.get("tech") != {"i-t": "it", "OCPT": "ocp", "ECN": "ecn"}[technique]
            or meta.get("原码来源") not in ("sample-usb", "sample-transport-replay")
            or meta.get("接收状态") != "正在采集"
            or not isinstance(fields, dict)
            or str(fields.get("charge") or "").strip()
            or _variable_stop(meta.get("运行中截止"))
        ):
            return None
    elif meta.get("格式") not in ("VoltLab USB", "VoltLab 接收记录 VLRX/1") or meta.get("方法") not in (
        "i-t",
        "OCPT",
        "ECN",
    ):
        return None
    points, dt = meta.get("计划点数"), meta.get("采样间隔 / s")
    maximum = {"i-t": 0xFFFFFFFF, "OCPT": 0xFFFFFFFF, "ECN": 10_000_000}.get(
        getattr(name, "technique", None), 5_000_000
    )
    if (
        type(points) is not int
        or not len(x) <= points <= maximum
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


def increasing_finite(x, y):
    for i in range(0, len(x), 32768):
        a = x[max(0, i - 1) : i + 32768]
        if not (np.isfinite(a).all() and (a[1:] > a[:-1]).all() and np.isfinite(y[i : i + 32768]).all()):
            return False
    return True


def _extrema(values):
    # A single time bin can itself exceed memory on a long, strided VLT view.
    lo = hi = 0
    for start in range(0, len(values), 32768):
        part = values[start : start + 32768]
        a, b = start + part.argmin(), start + part.argmax()
        if values[a] < values[lo]:
            lo = a
        if values[b] > values[hi]:
            hi = b
    return lo, hi


def visible_path(x, y, limits, *, bins=2048):
    """Bound only the live line. Keep both edges and both extrema per time bin."""
    if len(x) <= 4 * bins:
        return x, y
    x, y = np.asarray(x), np.asarray(y)
    if not increasing_finite(x, y):
        return x, y
    # One neighbour outside each edge is required to clip a crossing
    # segment correctly, even when there are no samples inside the zoom.
    low, high = sorted(limits)
    start = max(0, int(np.searchsorted(x, low)) - 1)
    stop = min(len(x), int(np.searchsorted(x, high, side="right")) + 1)
    x, y = x[start:stop], y[start:stop]
    if len(x) <= 4 * bins:
        return x, y
    # Fixed-interval time series only. Indices stay strictly ordered,
    # including a max before a min or a plateau in the same bin.
    width = (len(y) + bins - 1) // bins
    end = len(y) // width * width
    blocks = y[:end].reshape(-1, width)
    left = np.arange(0, end, width)
    # Reducing a strided matrix in one pass copies the entire current column.
    minima = np.empty_like(left)
    maxima = np.empty_like(left)
    batch = max(1, 32768 // width)
    for i in range(0, len(left), batch):
        sl = slice(i, i + batch)
        if width > 32768:
            minima[i], maxima[i] = _extrema(blocks[i])
        else:
            minima[sl] = blocks[sl].argmin(axis=1)
            maxima[sl] = blocks[sl].argmax(axis=1)
    keep = [left, left + minima, left + maxima, left + width - 1]
    if end < len(y):
        tail = y[end:]
        low_index, high_index = _extrema(tail)
        keep.append([end, end + low_index, end + high_index, len(y) - 1])
    idx = np.unique(np.concatenate(keep))
    return x[idx], y[idx]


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
    magnitude = max(
        (max(abs(float(np.min(row[1]))), abs(float(np.max(row[1])))) for row in rows), default=0.0
    )
    if extent is not None:
        magnitude = max(magnitude, abs(extent))
    elif len(rows) == 1:
        meta = getattr(rows[0][0], "metadata", None) or {}
        if meta.get("接收状态") in ("正在接收", "等待数据", "采集中", "正在采集"):
            end = fixed_time_end(result)
            if end is not None:
                magnitude = max(magnitude, end)
    if not math.isfinite(magnitude):
        raise ValueError("时间坐标中有非有限值")
    return Axis(unit_for_extent(magnitude))


def _variable_stop(record):
    if not record:
        return False
    # The audit retains cancelled conditions. Only the active rule can
    # shorten a fixed run. Unknown evidence does not justify a fixed end.
    edits = record.get("edits") if isinstance(record, dict) else None
    return not (
        isinstance(edits, list)
        and edits
        and isinstance(edits[-1], dict)
        and edits[-1].get("mode") == "off"
        and record.get("hit") is None
    )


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
