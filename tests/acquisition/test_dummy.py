"""No physical port. Isolated internal-resistor transactions and failure recovery."""

import itertools
from dataclasses import replace

import pytest

from tools.verify.acquisition.link_check import main
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import chi660, dummy, ocpt_run

COEFF = dict(channel=1, span=10.0, zero=0.0, gain=1.0)


def check_input(v):
    return round(50000 * (32768 - v * 32768 / 10)).to_bytes(4, "little")


class Peer(Replies):
    def __init__(self, p, raw, check=0.0):
        init = [
            (b"\x55\xaa" + pkt, check_input(check) if pkt == dummy.CHECK else b"") for pkt, ms in p.setup
        ]
        if abs(check - p.mv / 1000) > 0.1:
            init = init[:13]
        else:
            init.append((b"\x55\xaa" + p.request, raw))
        super().__init__(init + [(b"\x55\xaa" + pkt, b"") for pkt, ms in p.finish])
        self.stops = 0

    def write(self, value):
        if value == b"\x1b":
            self.stops += 1
            return 1
        return super().write(value)


@pytest.fixture
def bench(monkeypatch):
    monkeypatch.setattr(chi660, "sleep", lambda t: None)
    monkeypatch.setattr(ocpt_run, "sleep", lambda t: None)
    ticks = itertools.count()
    monkeypatch.setattr(ocpt_run, "perf_counter", lambda: next(ticks) * 0.001)
    log = {}
    points = []

    def go(port, plan, stop_after=None):
        dummy.execute(
            chi660.Link(port, log),
            plan,
            COEFF,
            lambda s: None,
            lambda raw, elapsed: points.append(raw),
            lambda: len(points) == stop_after,
        )

    return go, points, log


@pytest.mark.parametrize("dt", [0.02, 0.05, 0.1, 0.125, 0.2, 0.25, 0.5])
@pytest.mark.parametrize("mv", dummy.LEVELS)
def test_exact_profile_and_finish(bench, dt, mv):
    go, points, log = bench
    plan = dummy.amperometry(mv, dt, 8)
    c = plan.channel(COEFF)
    raw = int(32768 * c.divider).to_bytes(c.size, "little")
    port = Peer(plan, 8 * raw)
    go(port, plan)
    assert points == [raw] * 8 and not port.steps and port.stops == 2
    assert len(log["steps"]) == 33 and not any(a["slot"] == 2 for a in log["steps"])
    assert log["series"]["state"] == "complete" and log["exit_sequence"] == "sent"
    assert log["connection_check"]["passed"]


@pytest.mark.parametrize("failure", ["check", "short", "stop", "large"])
def test_no_retry_and_shutdown(bench, failure):
    go, points, log = bench
    plan = dummy.amperometry(0, 0.1, 10)
    raw = (32768 * 40000).to_bytes(4, "little")
    other = (40000 * 40000).to_bytes(4, "little")
    data = {"short": raw * 4 + b"\0", "large": other + 9 * raw}.get(failure, 10 * raw)
    port = Peer(plan, data, 0.2 if failure == "check" else 0)
    if failure == "stop":
        go(port, plan, 3)
    else:
        with pytest.raises(IOError):
            go(port, plan)
    assert log["exit_sequence"] == "sent" and not port.steps
    assert (
        len(points)
        == log["series"]["received"]
        == {"stop": 3, "short": 4, "large": 1, "check": 0}[failure]
    )
    assert port.stops == (0 if failure == "check" else 2)
    if failure == "check":
        assert not log["connection_check"]["passed"]
        assert not any(r["slot"] == 26 for r in log["steps"])


def test_guard_ranges():
    p = dummy.amperometry(0, 0.1, 10)
    for fields in (dict(range_code=3), dict(sensitivity=1e-5), dict(setup=((b"\2\0\0\0", 0),))):
        with pytest.raises(ValueError):
            replace(p, **fields)
    for values in ((True, 0.1, 10), (100, 0.1, 10), (0, 1, 3), (0, 0.1, 301), (0, 0.02, 601)):
        with pytest.raises(ValueError):
            dummy.amperometry(*values)


def test_no_unconfirmed_or_mixed_cli_mode(monkeypatch):
    monkeypatch.setattr(dummy, "isolated", lambda *a, **kw: pytest.fail("must not attempt a connection"))
    common = ["--port", "COM8", "--baud", "115200", "--interval", ".1", "--points", "10"]
    case = ["--internal", "i-t", "--millivolts", "0"]
    for args in (
        case,
        case + ["--isolated", "--ocpt"],
        ["--isolated", "--internal", "i-t"],
        ["--isolated", "--millivolts", "0"],
        ["--isolated", "--internal", "i-t", "--millivolts", "50"],
    ):
        with pytest.raises(SystemExit):
            main(common + args)


@pytest.mark.parametrize("method", dummy.SWEEPS)
@pytest.mark.parametrize("width", dummy.SPANS)
@pytest.mark.parametrize("up", [True, False])
def test_sweeps(bench, method, width, up):
    go, points, log = bench
    plan = dummy.resolve(dict(method=method, width=width, rate=20, up=up))
    c = plan.channel(COEFF)
    raw = int(32768 * c.divider).to_bytes(c.size, "little")
    peer = Peer(plan, raw * plan.count)
    go(peer, plan)
    x = list(dummy.coordinates(plan, c))
    assert len(points) == len(x) == plan.count
    assert not peer.steps and peer.stops == (0 if method == "SCV" else 2)
    assert (x[1] > x[0]) == up and max(map(abs, x)) < 0.02001
    if method == "CV":
        assert x[0] == 0 and abs(abs(x[width]) - width / 1000) < 1e-6
        assert (x[width - 1] < x[width] > x[width + 1]) == up
    assert log["exit_sequence"] == "sent" and log["series"]["state"] == "complete"
    assert all(step["slot"] != 2 for step in log["steps"])


def test_reject_conflicting_plan_before_connection():
    fields = dict(method="CV", width=10, rate=20, up=True)
    for bad in (dict(width=500), dict(method="LSV", up=0), dict(rate=20.0), dict(extra=1)):
        with pytest.raises(ValueError):
            dummy.resolve(dict(fields, **bad))
    with pytest.raises(ValueError):
        dummy.resolve(fields, 0.1, 30)
    with pytest.raises(ValueError):
        dummy.resolve(fields, 0.05, 40)
