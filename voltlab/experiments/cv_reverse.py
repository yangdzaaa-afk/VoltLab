"""Interactive CV turns on the 21.02 streaming path, with host-side X reconstruction."""

from copy import deepcopy
from threading import Lock
from types import SimpleNamespace

from voltlab.acquisition.decoders.adc import single

FIELD = "CV 手动反扫"
COMMAND = b"\x12"
SCAN_SOURCE = "原厂扫描坐标，相对实际参比；非端子实测电位"


def prefix_events(events, count):
    """Events visible to a durable or bookmarked prefix, without editing the source."""
    data = deepcopy([e for e in events if e["requested"] <= count])
    if data and data[-1].get("sentAfter", 0) > count:
        data[-1] = dict(requested=data[-1]["requested"], segment=data[-1]["segment"], state="queued")
    elif data and "queuedBytes" in data[-1]:
        event = data[-1]
        clipped = count - event["sentAfter"]
        if event["state"] == "interrupted" and clipped <= len(event["queuedBytes"]):
            event["state"] = "draining"
        event["queuedBytes"] = event["queuedBytes"][:clipped]
        if event.get("appliedAfter", 0) > count:
            del event["appliedAfter"]
            event["state"] = "draining"
    return data


def coordinate_source(events):
    """Describe host-side inference without attributing any measured terminal voltage."""
    if events and events[-1]["state"] in ("sending", "draining", "interrupted", "write-failed"):
        return (
            f"第 {events[-1]['sentAfter']} 点后尝试发出反扫指令，未确认换向。"
            "横轴由主机推算，非端子实测电位，请核对峰位。"
        )
    turns = [e for e in events if e["state"] == "inferred"]
    if not turns:
        return SCAN_SOURCE
    turn = turns[-1]
    return (
        f"主机推算反扫 {len(turns)} 次。最近一次在第 {turn['sentAfter']} 点后发令，"
        f"第 {turn['appliedAfter']} 点后接收队列为空，主机据此换向。"
        "未逐点测量端子电位，实际转向点和末段电位可能偏移，请核对峰位。"
    )


def available(spec, fields):
    # 0x50FA70: CV only, simultaneous acquisition and at most 0.500001 V/s.
    # A separate final potential changes the count budget. Don't extrapolate
    # this branch to that program or to post-run buffered data.
    return (
        spec.method == "CV"
        and spec.mode in (2, 4, 5, 6, 14)
        and (spec.step >= 0.000999999 or spec.mode == 6)
        and single(float(fields["v"]) / 1000) <= 0.500001
        and not str(fields.get("endE", "")).strip()
    )


class Control:
    def __init__(self, axis, fields):
        self.axis = axis
        self.segments = int(float(fields["cl"]))
        self.lock = Lock()
        self.events = []
        self.pending = None
        self.applied = 0
        self.closed = False
        self.end = None

    def _editable(self):
        return not self.closed and self.pending is None and self._room()

    def _room(self):
        a = self.axis
        # The compulsory next point may itself reach an automatic boundary.
        other = a.pos + a.delta if a.up else a.pos - a.delta
        return (
            a.segment <= self.segments
            and 0 < a.count < a.length - 1
            and a.lo - a.tol <= other <= a.hi + a.tol
        )

    def status(self, running):
        with self.lock:
            return dict(
                revision=len(self.events),
                segment=self.axis.segment,
                segments=self.segments,
                editable=running and self._editable(),
                applied=self.applied,
                state=self.events[-1]["state"] if self.events else "",
                end=self.end,
            )

    def request(self, revision, segment):
        with self.lock:
            a = self.axis
            if (
                not self._editable()
                or type(revision) is not int
                or revision != len(self.events)
                or type(segment) is not int
                or segment != a.segment
            ):
                raise ValueError("扫描段已改变或反扫请求已在处理，未重复发出")
            self.pending = dict(requested=a.count, segment=segment, state="queued")
            self.events.append(self.pending)

    def coordinate_source(self):
        with self.lock:
            return coordinate_source(self.events)

    def record(self, count, *, close=False):
        with self.lock:
            self.closed |= close
            return prefix_events(self.events, count)

    def boundary(self, port, count, cancel):
        """Only on the USB reader, after every conversion in the displayed point passed."""
        a = self.axis
        event = self.pending
        if event is None and not self.applied:
            return False
        if count != a.count:
            raise IOError("反扫收数与电位坐标未同步")
        # Never hold a lock needed by the live UI across a serial call.
        if event and event["state"] == "queued":
            if cancel():
                return False
            if event["segment"] == a.segment and self._room():
                with self.lock:
                    event.update(state="sending", sentAfter=count, command=COMMAND.hex())
                try:
                    if port.write(COMMAND) != 1:
                        raise IOError("CV 反扫指令未完整写入")
                except Exception:
                    with self.lock:
                        event.update(state="write-failed")
                    raise
                with self.lock:
                    event.update(state="draining", queuedBytes=[])
                return False
            with self.lock:
                event.update(state="late")
                self.pending = None
        elif event:
            # 0x71679B / 0x719E85 skip the queue poll on the sending
            # iteration. At least one more full window uses the old leg.
            if cancel():
                with self.lock:
                    event.update(state="interrupted")
                return False
            waiting = port.in_waiting
            if type(waiting) is not int or waiting < 0:
                raise IOError("CV 反扫时无法确认接收队列")
            with self.lock:
                event["queuedBytes"].append(waiting)
                if event["segment"] != a.segment or count >= a.length:
                    raise IOError("CV 反扫与原转向点或点数上限重叠，无法确认转向位置")
                if not waiting:
                    a.reverse()
                    event.update(state="inferred", appliedAfter=count)
                    self.applied += 1
                    self.pending = None
        with self.lock:
            if self.applied and a.segment > self.segments:
                self.end = count
                return True
            return False


def verify_events(events, count):
    """Return turn positions justified by the recorded writes and queue observations."""
    turns = {}
    prev = 0
    for i, event in enumerate(events):
        at, leg, state = (event.get(k) for k in ("requested", "segment", "state"))
        if type(at) is not int or not prev <= at <= count or at < 1 or type(leg) is not int or leg < 1:
            raise ValueError("CV 反扫请求顺序或段号无效")
        if state in ("queued", "late"):
            if set(event) != {"requested", "segment", "state"}:
                raise ValueError("未发出的 CV 反扫请求不能有指令记录")
            prev = at
            continue
        sent, queue = event.get("sentAfter"), event.get("queuedBytes")
        if (
            state not in ("inferred", "draining", "interrupted")
            or event.get("command") != COMMAND.hex()
            or type(sent) is not int
            or not at <= sent <= count
            or type(queue) is not list
            or any(type(v) is not int or v <= 0 for v in queue[:-1])
        ):
            raise ValueError("CV 反扫发令或入站队列证据无效")
        prev = sent + len(queue)
        if state in ("draining", "interrupted"):
            if (
                prev + int(state == "interrupted") != count
                or i != len(events) - 1
                or queue
                and (type(queue[-1]) is not int or queue[-1] <= 0)
                or "appliedAfter" in event
            ):
                raise ValueError("未确认的 CV 转向不能修改扫描轴")
        elif (
            not queue
            or type(queue[-1]) is not int
            or queue[-1] != 0
            or type(event.get("appliedAfter")) is not int
            or prev != event["appliedAfter"]
            or prev > count
        ):
            raise ValueError("CV 反扫位置与实际入站队列不符")
        else:
            turns[prev] = leg
    return turns


def verify_record(name, x, bounds):
    from . import sample_linear

    meta = name.metadata
    series = meta.get("样品采集核查", {}).get("series", {})
    events = meta.get(FIELD)
    if events is None and "manual_reverse" not in series:
        return
    if not events or events != series.get("manual_reverse"):
        raise ValueError("CV 手动反扫记录与采集核查不一致")
    spec = SimpleNamespace(**series["spec"])
    audit = meta["输入方案标度审核"]
    f = audit["operationalPlan"]["fields"]
    if not available(spec, f):
        raise ValueError("本扫描程序不支持手动反扫")
    axis, first, span = sample_linear.coordinates(spec, f, bounds(f))
    turns = verify_events(events, len(x))
    legs = int(float(f["cl"]))
    offset = audit.get("referenceOffsetV")
    adjusted = name.source.get("方案折算电位 / V vs. RHE")
    manual = False
    for i, value in enumerate(x):
        segment = axis.segment if manual else 1 if i < first else 2 + (i - first) // span
        if (
            axis.segment > legs
            or next(axis) != value
            or name.source["扫描段号"][i] != segment
            or adjusted is not None
            and adjusted[i] != value + offset
        ):
            raise ValueError("CV 手动反扫与记录电位、段号不一致")
        if i + 1 in turns:
            if axis.segment != turns[i + 1]:
                raise ValueError("CV 手动反扫与原计划换向重叠")
            axis.reverse()
            manual = True
    if series.get("manual_end") != (len(x) if manual and axis.segment > legs else None):
        raise ValueError("CV 手动反扫结束位置不一致")
