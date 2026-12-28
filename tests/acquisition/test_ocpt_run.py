"""Fault injection against the bench OCPT protocol; no COM port access."""

import itertools
import json
import struct

import pytest

from tools.verify.acquisition import link_check
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660
from voltlab.acquisition import ocpt_run as run

PREFIX = b"\x55\xaa"
RATE = 0.1
N = 10
COEFF = {"zero": 0.002, "gain": 1.001}
GOOD = struct.pack("<I", 32768 * 40000)


class Device(Replies):
    def __init__(self, interval, points, data):
        t = run.plan(interval, points)
        before = [(PREFIX + cmd, b"") for cmd, ms in run.setup(interval)]
        after = [(PREFIX + cmd, b"") for cmd, ms in run.finish()]
        super().__init__(before + [(PREFIX + run._series(t), data)] + after)
        self.stops = 0
        self.running = False
        self.short = False

    def write(self, value):
        if value == b"\x1b":
            self.stops += 1
            if self.stops == 2:
                self.running = False
            return 1
        if value[0] == 26:
            self.running = True
        return super().write(value)

    def read(self, n):
        return super().read(1 if self.short and self.running else n)


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.setattr(chi660, "sleep", lambda t: None)
    monkeypatch.setattr(run, "sleep", lambda t: None)
    clock = itertools.count()
    monkeypatch.setattr(run, "perf_counter", lambda: next(clock) * 0.001)
    trace = {}
    spec = []
    points = []

    def go(port, cancel=lambda: False, send=None, dt=RATE, n=N):
        link = chi660.Link(port, trace)
        run.execute(
            link,
            dt,
            run.plan(dt, n),
            COEFF,
            spec.append,
            send or (lambda data, elapsed: points.append(data)),
            cancel,
        )
        return spec[0]

    return go, trace, points


@pytest.mark.parametrize("dt", run.FILTER)
@pytest.mark.parametrize("short", [False, True])
def test_series(bench, dt, short):
    go, trace, points = bench
    t = run.plan(dt, N)
    signal = (32768 * (t.low + (t.high << 16))).to_bytes(t.mode, "little")
    port = Device(dt, N, signal * N)
    port.short = short
    spec = go(port, dt=dt)
    assert len(trace["steps"]) == 39 and all(step["complete"] for step in trace["steps"])
    assert len(points) == N and points == [signal] * N
    assert spec.length == N and spec.mode == t.mode
    assert port.stops == 2 and not port.steps
    assert trace["exit_sequence"] == "sent" and trace["series"]["state"] == "complete"


@pytest.mark.parametrize("length", range(0, 40))
def test_short_and_stalled(bench, length):
    go, trace, points = bench
    port = Device(RATE, N, (GOOD * N)[:length])
    with pytest.raises(TimeoutError):
        go(port)
    assert port.stops == 2 and not port.steps
    assert trace["series"]["partial_bytes"] == length % 4
    assert len(points) == length // 4
    assert trace["series"]["state"] == "interrupted" and trace["exit_sequence"] == "sent"


def test_abort_before_launch(bench):
    go, trace, points = bench
    port = Device(RATE, N, b"")
    go(port, lambda: True)
    assert trace["series"]["state"] == "cancelled" and not port.sent and not points


def test_cancel_in_stream(bench):
    go, trace, points = bench
    port = Device(RATE, N, GOOD * N)
    go(port, lambda: len(points) == 3)
    assert len(points) == 3 and port.stops == 2 and not port.steps
    assert trace["series"]["state"] == "cancelled" and trace["stop"]["trailing_bytes"] == 28


def test_bad_data(bench):
    go, trace, points = bench
    port = Device(RATE, N, GOOD + b"\xff" * 4)
    with pytest.raises(ValueError):
        go(port)
    assert len(points) == 1 and port.stops == 2 and not port.steps
    assert trace["exit_sequence"] == "sent"


def test_disk_error(bench):
    go, trace, points = bench
    port = Device(RATE, N, GOOD * N)

    def fail(*args):
        raise OSError("write")

    with pytest.raises(OSError, match="write"):
        go(port, send=fail)
    assert port.stops == 2 and not port.steps and trace["exit_sequence"] == "sent"


@pytest.mark.parametrize("bad", range(39))
def test_handshake_failure_never_retried(bench, bad):
    go, trace, points = bench
    port = Device(RATE, N, GOOD * N)
    send = port.write

    def drop(data):
        result = send(data)
        if len(port.sent) == 3 * bad + 1:
            port.rx.clear()
        return result

    port.write = drop
    with pytest.raises(OSError):
        go(port)
    assert len(port.sent) == 3 * bad + 1
    assert trace["exit_sequence"] != "sent"
    assert len(points) == (N if bad >= 25 else 0)


def test_bad_settings():
    for dt, n in [
        (True, N),
        (RATE, True),
        (0.123, N),
        (0.1, 3001),
        (1.0, 301),
        (0.1, 1),
        (0.1, -1),
        (0.1, 5.1),
        (float("inf"), N),
    ]:
        with pytest.raises(ValueError):
            run.plan(dt, n)


def test_cli_fails_closed(capsys, monkeypatch):
    base = ["--ocpt", "--isolated", "--baud", "115200", "--port", "COM4"]
    for args in (
        base,
        base + ["--interval", ".1"],
        base + ["--interval", ".1", "--points", "1000"],
        base + ["--points", "20", "--interval", ".2", "--stop-after", "20"],
        ["--interval", "1"],
    ):
        with pytest.raises(SystemExit):
            link_check.main(args)
    assert link_check.main(base + ["--interval", ".6", "--points", "10"]) == 1
    assert "采样间隔" in json.loads(capsys.readouterr().out)["error"]


@pytest.mark.parametrize("reply", [b"\xe0" * 5 + b"\x55", b"\x55", b"", b"\xe0" * 50, b"!\x55"])
def test_delayed_first_exit_echo_only(bench, reply):
    go, trace, points = bench
    marker = b"\x55" + b"\xe0" * 10
    port = Device(RATE, N, GOOD * N + marker)
    send = port.write

    def pending(data):
        if port.stops == 2 and len(port.steps) == 14 and data == b"\x55":
            if reply:
                send(data)
            port.rx[:] = reply
            return 1
        return send(data)

    port.write = pending
    if reply.endswith(b"\x55") and b"!" not in reply:
        go(port)
        assert trace["exit_sequence"] == "sent" and not port.steps
        assert trace["stop"]["excess_bytes"] == 0
    else:
        with pytest.raises(OSError):
            go(port)
        assert trace["exit_sequence"] == "pending"
    assert trace["stop"]["marker_bytes"] == 11
    assert len(points) == N
