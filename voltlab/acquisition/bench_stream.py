"""Finite, point-by-point bench transport over one already authenticated pipe.

Control input is never forwarded to the instrument. A disconnect or expired
heartbeat asks the local USB driver to stop through its normal shutdown path.
"""

import json
import os
import sys
from queue import Full, Queue
from threading import Event, Thread
from time import monotonic

from voltlab import __version__

from . import dummy, noise_input, ocpt_run


class Control:
    def __init__(self):
        self.begin = Event()
        self.arm = Event()
        self.load = Event()
        self.stopped = Event()
        self.stage = "hello"
        self.reason = ""
        self.last = monotonic()

    def stop(self, reason):
        if not self.stopped.is_set():
            self.reason = reason
            self.stopped.set()

    def consume(self, key):
        if self.stopped.is_set():
            return
        self.last = monotonic()
        if key == b"S":
            self.stop("operator")
        elif key == b"B" and self.stage == "hello":
            self.stage = "opening"
            self.begin.set()
        elif key == b"A" and self.stage == "ready":
            self.stage = "recording"
            self.arm.set()
        elif key == b"L" and self.stage == "load":
            self.stage = "recording"
            self.load.set()
        elif key != b"H":
            self.stop("invalid" if key else "eof")

    def listen(self, fd):
        try:
            while not self.stopped.is_set():
                self.consume(os.read(fd, 1))
        except OSError:
            self.stop("eof")

    def cancel(self):
        if self.stage != "hello" and monotonic() - self.last > 3:
            self.stop("heartbeat")
        return self.stopped.is_set()

    def wait(self, event):
        deadline = monotonic() + 10
        while not event.wait(0.03):
            if monotonic() >= deadline:
                self.stop("timeout")
            if self.cancel():
                return False
        return not self.cancel()


class Pipe:
    """Bounded output. A slow network must never block the final USB requests."""

    def __init__(self, control, fd):
        self.fd = fd
        self.control = control
        self.pending = Queue(maxsize=256)
        self.writer = Thread(target=self._write, daemon=True)
        self.writer.start()

    def _write(self):
        try:
            while True:
                row = self.pending.get()
                if row is None:
                    return
                data = memoryview(row)
                while data:
                    n = os.write(self.fd, data)
                    if not n:
                        raise BrokenPipeError
                    data = data[n:]
        except OSError:
            self.control.stop("write")

    def emit(self, kind, **fields):
        data = json.dumps(dict(event=kind, **fields), allow_nan=False, separators=(",", ":"))
        try:
            self.pending.put_nowait(data.encode("ascii") + b"\n")
        except Full:
            self.control.stop("backlog")
            raise IOError("数据发送积压，已停止接收") from None

    def close(self):
        try:
            self.pending.put(None, timeout=0.5)
        except Full:
            self.control.stop("backlog")
        self.writer.join(timeout=2)
        if self.writer.is_alive():
            self.control.stop("write")


def serve(port, interval, points, control, emit, *, internal=None, noise_current=False):
    noise = noise_input.resolve(noise_current, internal, interval, points)
    load_check = False
    if noise:
        load_check = True
    elif internal is None:
        ocpt_run.plan(interval, points)
    else:
        load_check = dummy.resistor.supported(dummy.resolve(internal, interval, points))
    trace = {}
    index = 0

    def ready(spec):
        control.stage = "ready"
        emit("ready", firmware=trace["firmware"], spec=trace["series"]["spec"], dac=trace.get("dac"))
        control.wait(control.arm)

    def load_gate(report):
        if control.cancel():
            return False
        control.stage = "load"
        emit("load", connection_check=report)
        return control.wait(control.load)

    batched = internal is not None and internal["method"] == "FTACV"
    payload = bytearray()
    times = []

    def flush():
        if times:
            emit("block", index=index - len(times), raw=payload.hex(), elapsed=times.copy())
            times.clear()
            payload.clear()

    def received(raw, elapsed):
        nonlocal index
        if batched:
            times.append(elapsed)
            payload.extend(raw)
            index += 1
            if len(times) == dummy.ft_resistor.BATCH:
                flush()
        else:
            emit("point", index=index, raw=raw.hex(), elapsed=elapsed)
            index += 1

    emit(
        "hello",
        version=__version__,
        port=port,
        interval=interval,
        points=points,
        internal=internal,
        **({"noise_current": True} if noise else {}),
    )
    error = ""
    try:
        if control.wait(control.begin):
            driver = (
                noise_input.acquire
                if noise
                else dummy.acquire
                if internal is not None
                else ocpt_run.acquire
            )
            driver(
                port,
                confirmed=True,
                interval=interval,
                points=points,
                trace=trace,
                ready=ready,
                received=received,
                cancel=control.cancel,
                **(dict(internal=internal) if internal is not None else {}),
                **(dict(load_gate=load_gate) if load_check else {}),
            )
        else:
            trace.update(closed=True, series={"state": "cancelled"})
    except (OSError, ValueError, RuntimeError, KeyboardInterrupt) as exc:
        error = str(exc) or type(exc).__name__
    # Deliver a short final block after a stop, overload or interrupted read.
    # A broken writer must not be retried or hold up the USB restore sequence.
    if control.reason not in ("write", "backlog"):
        flush()
    if control.reason not in ("", "operator") and not error:
        error = "远程控制中断，实验电脑已请求停止"
    emit(
        "done",
        count=index,
        state=trace.get("series", {}).get("state", "interrupted"),
        closed=trace.get("closed", False),
        exit_sequence=trace.get("exit_sequence"),
        stop=trace.get("stop"),
        wave=trace.get("wave"),
        communication=dummy.frequency.communication(trace.get("steps", ()))
        if internal and internal["method"] == "IMP"
        else None,
        connection_check=trace.get("connection_check"),
        reason=control.reason,
        error=error,
    )
    return 1 if error else 0


def stdio(server, *args, **kwargs):
    control = Control()
    reader, writer = sys.stdin.fileno(), sys.stdout.fileno()
    if sys.platform == "win32":
        import msvcrt

        for fd in (reader, writer):
            msvcrt.setmode(fd, os.O_BINARY)
    pipe = Pipe(control, writer)
    try:
        Thread(target=control.listen, args=(reader,), daemon=True).start()
        return server(*args, control=control, emit=pipe.emit, **kwargs)
    finally:
        pipe.close()


def stream(port, interval, points, *, internal=None, noise_current=False):
    return stdio(serve, port, interval, points, internal=internal, noise_current=noise_current)
