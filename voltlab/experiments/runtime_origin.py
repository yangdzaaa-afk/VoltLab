"""Display-only i-t origins. Absolute points, charge and the acquisition clock never change."""

from math import isfinite

import numpy as np

from voltlab.acquisition.decoders.adc import single

FIELD = "i-t 相对读数归零"
VERSION = "display-only-v1"


def available(spec):
    # 21.02 shared menu predicate at 0x50FB10. No buffered reads.
    return spec.method == "i-t" and spec.mode in (2, 4, 5) and single(spec.interval) >= 0.0019999


class Origins:
    """Called under the stream point lock. Events refer to one-based complete primary points."""

    def __init__(self):
        self.events = []
        self.offsets = {"time": 0.0, "current": 0.0}

    def change(self, revision, axis, count, seconds, amps):
        if type(revision) is not int or revision != len(self.events):
            raise ValueError("归零记录已变化，请按最新读数操作")
        if axis not in ("time", "current") or type(count) is not int or count < 1:
            raise ValueError("请选择有效的时间或主电流读数")
        if not (isfinite(seconds) and isfinite(amps)) or seconds <= 0:
            raise ValueError("归零点读数无效")
        event = dict(after=count, axis=axis, time_s=float(seconds), current_A=float(amps))
        self.events.append(event)
        self.offsets[axis] = event["time_s" if axis == "time" else "current_A"]

    def status(self, editable, count, seconds, amps):
        return dict(
            editable=editable,
            revision=len(self.events),
            point=count,
            time_s=float(seconds) - self.offsets["time"],
            current_A=float(amps) - self.offsets["current"],
        )

    def record(self, count):
        return dict(version=VERSION, events=[e.copy() for e in self.events if e["after"] <= count])


def replay(item):
    """Derive relative coordinates from a reopened absolute trace and verify the recorded anchors.

    The point used as a reference stays in the previous segment. The first new
    point is one nominal interval after a time reset, even across a pause.
    Auxiliary voltage is still indexed by the same absolute point number.
    """
    name, (kind, x, y, _) = item
    record = name.metadata[FIELD]
    if (
        name.technique != "i-t"
        or kind != "t"
        or len(x) != len(y)
        or not isinstance(record, dict)
        or record.get("version") != VERSION
        or not isinstance(record.get("events"), list)
        or not record["events"]
    ):
        raise ValueError("i-t 归零记录格式不符")
    times, currents = np.array(x, dtype=float), np.array(y, dtype=float)
    origin = Origins()
    start = 0
    for revision, event in enumerate(record["events"]):
        end = event.get("after") if isinstance(event, dict) else None
        if type(end) is not int or not max(1, start) <= end <= len(x):
            raise ValueError("归零点号无效")
        times[start:end] -= origin.offsets["time"]
        currents[start:end] -= origin.offsets["current"]
        origin.change(revision, event.get("axis"), end, x[end - 1], y[end - 1])
        if event != origin.events[-1] or any(type(event[k]) is bool for k in ("time_s", "current_A")):
            raise ValueError("归零点与绝对读数不符")
        start = end
    times[start:] -= origin.offsets["time"]
    currents[start:] -= origin.offsets["current"]
    return times, currents
