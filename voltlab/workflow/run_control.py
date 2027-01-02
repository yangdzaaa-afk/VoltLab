"""Additional operator stops evaluated on already protected sample windows.

21.02 0x734AD3 / 0x75B413 use the absolute, inclusive comparisons at 0x70C840.
A live edit is a local instruction to stop, never a change to the approved
experiment, its hard limits, the firmware program or the next queue item.
"""

from math import isfinite

import numpy as np

from voltlab.acquisition.decoders.adc import single
from voltlab.experiments.thresholds import crosses

FIELD = "运行中截止"
_INVALID = "运行中截止的设置顺序、实测读数或停止位置不一致"


def _limit(mode, value, maximum):
    if mode == "off" and value is None:
        return None
    if (
        mode not in ("charge", "above", "below")
        or type(value) not in (int, float)
        or (type(value) is float and not isfinite(value))
    ):
        raise ValueError("请选择本次截止条件并填写有限数值")
    if mode == "charge":
        if not 1e-12 <= value <= 100_000:
            raise ValueError("电量截止值应为 1e-12 至 100,000 C")
    elif (
        value < 0
        or value >= maximum
        or (mode == "above" and not value)
        or (value and not single(value))
        or single(value) >= maximum
    ):
        raise ValueError(f"本次电流截止值须小于原保护限值 {maximum:g} A，电流上限须为正数")
    return single(value)


def _hit(index, current, charge):
    return dict(index=index, current_A=float(current), charge_C=float(charge))


class OperatorStop:
    """All mutations happen under the sample receiver's existing point lock."""

    def __init__(self, max_current):
        self.maximum = max_current
        self.edits = []
        self.hit = None
        self.closed = False

    def status(self, editable):
        return dict(
            editable=editable,
            revision=len(self.edits),
            latest=dict(self.edits[-1]) if self.edits else None,
            maxCurrentA=self.maximum,
            hit=dict(self.hit) if self.hit else None,
        )

    def change(self, count, revision, mode, value):
        if type(revision) is not int or revision != len(self.edits):
            raise ValueError("本次截止条件已变更，请核对后再修改")
        limit = _limit(mode, value, self.maximum)
        prior = self.edits[-1] if self.edits else None
        if (prior and prior["mode"] == mode and prior["limit"] == limit) or (not prior and mode == "off"):
            raise ValueError("本次截止条件未变化")
        # 'after' is local to the main stage, never the number of rendered
        # or committed points. Prior charge is included, prior hits are not.
        self.edits.append(dict(after=count, mode=mode, value=value, limit=limit))
        return self.status(True)

    def reached(self, index, current, charge):
        if not self.edits or self.hit:
            return False
        rule = self.edits[-1]
        mode = rule["mode"]
        if mode == "off":
            return False
        measured = abs(charge if mode == "charge" else current)
        triggered = measured <= rule["limit"] if mode == "below" else measured >= rule["limit"]
        if triggered:
            self.hit = _hit(index, current, charge)
            return True
        return False

    def record(self, count):
        # Published metadata never references an uncommitted future sample.
        if not self.edits:
            return None
        edits = [e for e in self.edits if e["after"] <= count]
        hit = self.hit if self.hit and self.hit["index"] <= count else None
        return dict(edits=edits, hit=hit) if edits else None


def verify(items):
    """Recompute first crossing only where each edit was in force."""
    name, (_, _, current, _) = items[-1]
    meta = name.metadata
    record = meta.get(FIELD)
    trace = meta.get("样品采集核查")
    witness = trace.get("operator_stop") if isinstance(trace, dict) else None
    if record is None and witness is None and "运行中截止点" not in meta:
        return
    maximum = meta.get("电流检查限值 / A")
    if (
        type(maximum) not in (int, float)
        or maximum <= 0
        or (type(maximum) is float and not isfinite(maximum))
        or not isinstance(trace, dict)
        or not isinstance(trace.get("envelope"), dict)
        or maximum != trace["envelope"].get("maxCurrentA")
        or not isinstance(record, dict)
        or set(record) != {"edits", "hit"}
        or not isinstance(record["edits"], list)
        or not record["edits"]
        or record != witness
        or any((n.metadata.get("样品采集核查") or {}).get("operator_stop") != witness for n, _ in items)
    ):
        raise ValueError(_INVALID)
    q = name.source.get("接收累积电量 / C")
    if q is None or len(q) != len(current):
        raise ValueError(_INVALID)
    edits = record["edits"]
    validation = OperatorStop(maximum)
    last = 0
    for i, edit in enumerate(edits):
        if not isinstance(edit, dict) or set(edit) != {"after", "mode", "value", "limit"}:
            raise ValueError(_INVALID)
        start = edit["after"]
        if type(start) is not int or not 1 <= start <= len(current) or last > start:
            raise ValueError(_INVALID)
        validation.change(start, i, edit["mode"], edit["value"])
        if validation.edits[-1] != edit:
            raise ValueError(_INVALID)
        last = start
    for i, edit in enumerate(edits):
        if edit["mode"] == "off":
            continue
        start = edit["after"]
        end = edits[i + 1]["after"] if i + 1 < len(edits) else len(current)
        signal = q if edit["mode"] == "charge" else current
        for at in range(start, end, 32768):
            hits = crosses(signal[at : min(at + 32768, end)], edit["limit"], edit["mode"])
            if np.any(hits):
                j = at + int(np.argmax(hits))
                if j + 1 != len(current) or i + 1 != len(edits):
                    raise ValueError(_INVALID)
                validation.hit = _hit(j + 1, current[j], q[j])
    index = validation.hit["index"] if validation.hit else None
    if record["hit"] != validation.hit or any(n.metadata.get("运行中截止点") != index for n, _ in items):
        raise ValueError(_INVALID)
