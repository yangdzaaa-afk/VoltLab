"""21.02 streaming pause. Only the reader thread can write to the serial link."""

from copy import deepcopy
from math import isfinite
from threading import Lock
from time import perf_counter, sleep
from types import SimpleNamespace

from voltlab.acquisition import trailer
from voltlab.acquisition.decoders.adc import single

FIELD = "采集暂停记录"
PAUSE, RESUME = b"\x13", b"\x11"
DELAY = 0.1


def available(spec, fields):
    # 0x50F8C7: rate and sampling period are compared after a float32 store.
    if spec.method == "i-t":
        return spec.mode in (2, 4, 5) and spec.interval >= 0.001999999
    return (
        spec.method in ("CV", "LSV")
        and spec.mode in (2, 4, 5, 6, 14)
        and (spec.step >= 0.000999999 or spec.mode == 6)
        and single(float(fields["v"]) / 1000) <= 0.500001
    )


class Control:
    """UI requests are consumed between complete windows, never in a partial ADC word."""

    def __init__(self, spec, reverse, changed):
        self.reads = spec.reads
        self.reverse = reverse
        self.changed = changed
        self.lock = Lock()
        self.revision = 0
        self.phase = "running"
        self.held = False
        self.events = []

    def _phase(self, phase):
        self.phase = phase
        self.revision += 1
        self.changed.set()

    def _action(self):
        if self.phase == "held":
            return "resume"
        if self.phase == "running" and not (self.reverse and self.reverse.pending):
            return "pause"
        return None

    def status(self, active):
        with self.lock:
            return dict(
                phase=self.phase,
                revision=self.revision,
                held=self.held,
                action=self._action() if active else None,
                count=len(self.events),
            )

    def request(self, action, revision, count):
        with self.lock:
            if (
                type(revision) is not int
                or revision != self.revision
                or action not in ("pause", "resume")
                or action != self._action()
            ):
                raise ValueError("暂停状态已改变，未重复发送指令")
            self.requested = count
            self._phase("pausePending" if action == "pause" else "resumePending")

    def before_read(self, port, index, origin, cancel):
        if self.phase == "running":
            return
        if self.phase == "pausePending":
            if index % self.reads or cancel():
                return
            if port.write(PAUSE) != 1:
                raise IOError("暂停指令未完整写入，已请求停止")
            sent = perf_counter()
            with self.lock:
                self.origin = origin
                self.events.append(
                    dict(
                        requested=self.requested,
                        after=index // self.reads,
                        command=PAUSE.hex(),
                        at=sent - origin,
                    )
                )
                self.held = True
                self.until = sent + DELAY
                self._phase("held")
        # 0x70CC30 uses 100 ms after either command. Keep protecting and
        # recording conversions already in flight, including auxiliary pairs.
        # An empty receive queue is NOT an acknowledgement or a cell-off signal.
        while not cancel():
            waiting = port.in_waiting
            if type(waiting) is not int or waiting < 0:
                raise IOError("无法确认暂停时的接收队列，已请求停止")
            if waiting:
                return
            if perf_counter() >= self.until:
                if self.phase == "resuming":
                    with self.lock:
                        self._phase("running")
                    return
                if self.phase == "resumePending":
                    if cancel():
                        return
                    if port.write(RESUME) != 1:
                        raise IOError("恢复指令未完整写入，已请求停止")
                    sent = perf_counter()
                    with self.lock:
                        self.events[-1]["resume"] = dict(
                            requested=self.requested,
                            afterConversions=index,
                            command=RESUME.hex(),
                            at=sent - origin,
                        )
                        self.held = False
                        self.until = sent + DELAY
                        self._phase("resuming")
            sleep(0.01)

    def close(self, conversions):
        with self.lock:
            if self.held:
                self.events[-1]["stop"] = dict(
                    afterConversions=conversions,
                    at=perf_counter() - self.origin,
                )
            self._phase("closed")
            return self.events

    def record(self, count):
        with self.lock:
            entries = deepcopy([e for e in self.events if e["after"] <= count])
            if entries and self.phase != "closed":
                if entries[-1].get("resume", {}).get("afterConversions", 0) > count * self.reads:
                    del entries[-1]["resume"]
            return entries


def verify(name):
    """Check the independent host clock and receive positions, never synthesize time or charge."""
    meta = name.metadata
    trace = meta.get("样品采集核查", {})
    series = trace.get("series", {})
    events = meta.get(FIELD)
    if events is None and "pauses" not in series and "paused_after" not in trace.get("stop", {}):
        return
    error = "暂停指令、收数时序或退出证据不一致"
    if not events or not isinstance(events, list) or events != series.get("pauses"):
        raise ValueError(error)
    spec = SimpleNamespace(**series["spec"])
    fields = meta["输入方案标度审核"]["operationalPlan"]["fields"]
    if (
        spec.method != name.technique
        or series.get("load") != "sample"
        or series.get("external") is not True
        or not available(spec, fields)
        or str(fields.get("charge", "")).strip()
        or series.get("endpoint", {}).get("limit_C") is not None
    ):
        raise ValueError(error)
    times = name.source["主机收到时间 / s"]
    total = series["conversions"]
    if not len(times) * spec.reads <= total < (len(times) + 1) * spec.reads:
        raise ValueError(error)

    def checked(event, position, floor):
        t = event.get("at")
        point = position // spec.reads
        return (
            type(t) in (int, float)
            and isfinite(t)
            and t >= floor
            and t >= times[point - 1]
            and (point >= len(times) or t <= times[point])
        )

    previous = 0
    earliest = 0.0
    for i, event in enumerate(events):
        after = event.get("after")
        request = event.get("requested")
        if (
            event.get("command") != PAUSE.hex()
            or type(request) is not int
            or type(after) is not int
            or not 1 <= request <= after <= len(times)
            or request < previous // spec.reads
            or after * spec.reads < previous
            or after >= spec.length
            or not checked(event, after * spec.reads, earliest)
        ):
            raise ValueError(error)
        stop = "stop" in event
        end = event.get("stop" if stop else "resume", {})
        position = end.get("afterConversions")
        if (
            type(position) is not int
            or not after * spec.reads <= position <= total
            or not checked(end, position, event["at"] + (0 if stop else DELAY - 1e-6))
        ):
            raise ValueError(error)
        if stop:
            if "resume" in event or position != total or i != len(events) - 1:
                raise ValueError(error)
        elif (
            end.get("command") != RESUME.hex()
            or type(end.get("requested")) is not int
            or not after <= end["requested"] <= position // spec.reads
        ):
            raise ValueError(error)
        previous, earliest = position, end["at"] + DELAY - 1e-6
    receipt = trailer.inspect_sample(trace)
    if receipt.pause_verified:
        return
    if (
        receipt.marker != len(trailer.MARKER)
        or receipt.missing
        or not trailer.known_stop_echo(trace["stop"])
    ):
        raise ValueError(error)
