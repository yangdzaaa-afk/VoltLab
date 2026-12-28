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


@pytest.mark.parametrize("method", dummy.STEPS)
@pytest.mark.parametrize("ms", dummy.HOLD_MS)
@pytest.mark.parametrize("segments", [1, 2])
@pytest.mark.parametrize("up", [False, True])
@pytest.mark.parametrize("stop", [False, True])
def test_step_timing_current_and_end(bench, method, ms, segments, up, stop):
    go, points, log = bench
    p = dummy.step_check(method, 20, ms, segments, up)
    s = p.channel(COEFF)
    assert s.length == segments * 100 and p.interval == ms / 100000
    assert int.from_bytes(p.request[:2], "little") == 16
    assert not any(pkt[:2] == b"\x02\0" for pkt, _ in p.setup + p.finish)
    word = (s.divider * 33000).to_bytes(4, "little")
    port = Peer(p, word * s.length)
    go(port, p, stop_after=8 if stop else None)
    assert not port.steps and port.stops == (2 if stop else 0)
    assert log["series"]["state"] == ("cancelled" if stop else "complete")
    assert log["exit_sequence"] == "sent" and len(points) == (8 if stop else p.count)
    decode = dummy.Decoder(s)
    for j, (t, raw) in enumerate(zip(dummy.coordinates(p, s), points)):
        sample = decode(raw, j)
        assert t == pytest.approx((j + 1) * ms / 100000)
        assert sample.current == pytest.approx((33000 - 32768) * 10 / 32768 * 1e-4)
        assert sample.charge == pytest.approx(sample.current * t, rel=5e-6)
        assert sample.value == (sample.charge if method == "CC" else sample.current)


@pytest.mark.parametrize("m", dummy.STEPS)
def test_steps_cutoff_uses_current_even_when_charge_is_small(bench, m):
    go, points, log = bench
    plan = dummy.step_check(m, 20, 500, 1, True)
    n = plan.timing.low
    port = Peer(plan, (n * 37000).to_bytes(4, "little"))
    with pytest.raises(IOError, match="电流"):
        go(port, plan)
    assert len(points) == 1 and log["exit_sequence"] == "sent" and port.stops == 2 and not port.steps


@pytest.mark.parametrize(
    "bad",
    [
        dict(width=10),
        dict(segments=0),
        dict(segments=True),
        dict(hold_ms=50),
        dict(rate=10),
        dict(method="CA", width=21),
        dict(up=0),
    ],
)
def test_step_input_bounds(bad):
    base = dict(method="CC", width=15, hold_ms=500, segments=2, up=True)
    with pytest.raises(ValueError):
        dummy.resolve(dict(base, **bad))
    with pytest.raises(ValueError):
        dummy.resolve(base, 0.01, 200)


@pytest.mark.parametrize(
    "args",
    [
        ["--internal", "CA", "--width", "20", "--direction", "up", "--rate", "20"],
        ["--internal", "CC", "--width", "10", "--direction", "up", "--hold-ms", "500", "--segments", "1"],
        ["--internal", "CV", "--width", "20", "--direction", "up", "--rate", "20", "--segments", "2"],
        ["--internal", "i-t", "--millivolts", "0", "--hold-ms", "1000"],
    ],
)
def test_step_cli_rejects_wrong_method_fields(args):
    with pytest.raises(SystemExit):
        main(["--isolated", "--port", "COM8", "--baud", "115200", *args])


PULSE = [(method, period) for method, periods in dummy.pulses.PERIODS.items() for period in periods]


@pytest.mark.parametrize("method,period", PULSE)
@pytest.mark.parametrize("direction", [True, False])
@pytest.mark.parametrize("stop", [None, 6])
def test_two_readings_are_one_sample(bench, method, period, direction, stop):
    go, points, log = bench
    p = dummy.resolve(dict(method=method, width=15, period_ms=period, up=direction))
    s = p.channel(COEFF)
    parts = 1 if method == "NPV" else 2
    assert s.size == 4 * parts and s.length == 30 and p.interval == period / 1000
    raw = b"".join((s.divider * (32868 + i * 15)).to_bytes(4, "little") for i in range(parts))
    device = Peer(p, raw * p.count)
    go(device, p, stop_after=stop)
    assert points == [raw] * (stop or s.length) and not device.steps
    assert device.stops == (2 if stop or method == "DNPV" else 0)
    assert log["exit_sequence"] == "sent" and not any(a["slot"] == 2 for a in log["steps"])
    values = dummy.Decoder(s)(raw, 0)
    assert len(values.components) == parts
    assert abs(values.current) > 0
    if method == "SWV":
        assert len(values.values) == 3
        diff, forward, reverse = values.values
        assert diff == dummy.single(forward - reverse)
    axis = list(dummy.coordinates(p, s))
    assert (axis[0], axis[-1]) == pytest.approx((-0.014, 0.015) if direction else (0.014, -0.015))


@pytest.mark.parametrize("k", ["DPV", "DNPV", "SWV"])
@pytest.mark.parametrize("pos", [0, 1])
def test_pulse_each_accumulator_and_current_are_bounded(bench, k, pos):
    go, points, log = bench
    p = dummy.pulses.pulse_check(k, 10, 200, True)
    s = p.channel(COEFF)
    normal = (s.divider * 32768).to_bytes(4, "little")
    data = [normal, normal]
    data[pos] = (s.divider * 65535 + 1).to_bytes(4, "little")
    port = Peer(p, b"".join(data))
    with pytest.raises(ValueError, match="累加范围"):
        go(port, p)
    assert not points and port.stops == 2 and not port.steps
    high = (s.divider * 37000).to_bytes(4, "little")
    # Difference can be zero when both signals exceed the limit.
    port = Peer(p, high + high)
    with pytest.raises(IOError, match="电流"):
        go(port, p)
    assert points == [high + high] and port.stops == 2 and not port.steps


@pytest.mark.parametrize(
    "bad",
    [
        dict(period_ms=0),
        dict(period_ms=50),
        dict(method="pulse"),
        dict(width=16),
        dict(width=-15),
        dict(up=0),
        dict(hold_ms=500),
        dict(period_ms=100.0),
    ],
)
def test_invalid_pulse_controls(bad):
    with pytest.raises(ValueError):
        dummy.resolve(dict(dict(method="DPV", width=10, period_ms=200, up=True), **bad))


@pytest.mark.parametrize("method,words", [("DPA", 2), ("DDPA", 4), ("TPA", 1)])
@pytest.mark.parametrize("phase_ms", [50, 100, 200])
@pytest.mark.parametrize("up", [True, False])
@pytest.mark.parametrize("stop", [None, 3])
def test_timed_amperometry_measures_independent_windows(bench, method, words, phase_ms, up, stop):
    go, points, log = bench
    setting = dict(method=method, width=5, phase_ms=phase_ms, cycles=10, up=up)
    plan = dummy.resolve(setting)
    spec = plan.channel(COEFF)
    assert spec.kind == "t" and spec.size == 5 * words
    assert spec.divisors == (phase_ms * 500 // 3,) * words
    raw = b"".join((d * (32768 + 7 * j) + 1).to_bytes(5, "little") for j, d in enumerate(spec.divisors))
    peer = Peer(plan, raw * 10)
    go(peer, plan, stop)
    assert not peer.steps and peer.stops == 2 and len(log["steps"]) == 35
    assert log["steps"][21]["slot"] == {"DPA": 69, "DDPA": 70, "TPA": 71}[method]
    assert not any(step["slot"] == 2 for step in log["steps"])
    assert points == [raw] * (stop or 10)
    assert log["exit_sequence"] == "sent"
    result = dummy.Decoder(spec)(raw, 1)
    assert len(result.components) == words and result.current == result.values[-1]
    t = list(dummy.coordinates(plan, spec))
    assert t[5] != dummy.single(6 * spec.interval)
    assert t[-1] == pytest.approx(10 * plan.interval)
    for j in range(words):
        bad = raw[: 5 * j] + (spec.divisors[j] * 65535 + 1).to_bytes(5, "little") + raw[5 * j + 5 :]
        with pytest.raises(ValueError, match="累加范围"):
            ocpt_run.validate_counts(bad, spec)


@pytest.mark.parametrize(
    "bad",
    [
        dict(phase_ms=0),
        dict(phase_ms=50.0),
        dict(cycles=True),
        dict(cycles=21),
        dict(width=-5),
        dict(up="positive"),
        dict(method="IPAD"),
        dict(segments=3),
    ],
)
def test_timed_amperometry_rejects_unverified_plans(bad):
    trial = dict(method="DPA", width=5, phase_ms=50, cycles=10, up=False)
    with pytest.raises(ValueError):
        dummy.resolve(dict(trial, **bad))


class AlternatingPeer(Replies):
    def __init__(self, p, raw, mode):
        ac = dummy.alternating
        key = ac.identifier(p).to_bytes(2, "little")
        self.write_timeout = 0.11
        self.buffers = []
        self.table_next = False
        self.acks = 0
        self.stops = 0
        init = []
        response = {
            dummy.CHECK: check_input(0),
            ac.PROFILE: b"\3" if mode == "profile" else b"\0",
            ac.WAVE_QUERY: key if mode == "cached" else b"\0\0",
        }
        for cmd, _ in p.setup:
            init.append((cmd, response.get(cmd, b"")))
            if cmd == ac.WAVE_QUERY and mode != "cached":
                for header, buf in ac.tables(p):
                    init.append((header, b""))
                    self.buffers.append(buf)
                init.append((ac.WAVE_QUERY, key if mode != "mismatch" else b"\0\0"))
                if mode == "mismatch":
                    break
            if cmd == ac.PROFILE and mode == "profile":
                break
        if mode not in ("mismatch", "profile"):
            init.append((p.request, raw))
        init.extend((cmd, b"") for cmd, _ in p.finish)
        super().__init__([(b"\x55\xaa" + a, b) for a, b in init])

    def write(self, value):
        if self.table_next:
            assert self.write_timeout == 1
            assert value == self.buffers.pop(0)
            self.rx += b"\0"
            self.table_next = False
            return len(value)
        if value == b"\x1b":
            self.stops += 1
            return 1
        if value == b"\0":
            self.acks += 1
            return 1
        self.table_next = value.startswith(b"\x17\x00")
        return super().write(value)


@pytest.mark.parametrize("method", ["ACV", "SHACV"])
@pytest.mark.parametrize("frequency", [25, 50, 100])
@pytest.mark.parametrize(
    "mode", ["cached", "send", "stop", "mismatch", "profile", "common", "extreme", "corrupt"]
)
def test_ac_wave_interlocks_and_point_ack(bench, method, frequency, mode):
    go, points, log = bench
    p = dummy.resolve(dict(method=method, width=10, frequency=frequency, up=mode != "send"))
    spec = p.channel(COEFF)
    d = spec.divider * (spec.cycles >> 2)
    normal = (32768 * d).to_bytes(5, "little")
    level = {"common": 38000, "corrupt": 65536}.get(mode, 32768)
    aux = 42000 if mode == "extreme" else 32768
    row = (level * d).to_bytes(5, "little") * 4 + aux.to_bytes(2, "little") + b"\0\x80"
    port = AlternatingPeer(p, row * p.count, mode)
    if mode in ("mismatch", "profile", "common", "extreme", "corrupt"):
        with pytest.raises((IOError, ValueError)):
            go(port, p)
        assert not port.acks and len(points) == (1 if mode in ("common", "extreme") else 0)
        assert not (mode in ("mismatch", "profile") and port.stops)
    else:
        go(port, p, 4 if mode == "stop" else None)
        assert points == [normal * 4 + b"\0\x80" * 2] * (4 if mode == "stop" else p.count)
        assert port.acks == (3 if mode == "stop" else p.count)
        assert log["series"]["state"] == ("cancelled" if mode == "stop" else "complete")
        assert port.stops == 2
    assert not port.steps and not port.buffers and port.write_timeout == 0.11
    assert log["exit_sequence"] == "sent"
    assert not any(r["slot"] == 2 for r in log["steps"])


def test_ac_request_is_finite():
    args = dict(method="ACV", width=10, frequency=25, up=False)
    for bad in [
        dict(method="CV"),
        dict(width=True),
        dict(frequency=40),
        dict(frequency=25.0),
        dict(up=1),
        dict(width=30),
        dict(amplitude=50),
        dict(table=b""),
    ]:
        with pytest.raises(ValueError):
            dummy.resolve(dict(args, **bad))


@pytest.mark.parametrize(
    "width,up,dc",
    [
        (10, True, [32736, 3752, 25476, 6]),
        (10, False, [32799, 61783, 40059, 65529]),
        (20, True, [32704, 7504, 25476, 6]),
        (20, False, [32831, 58031, 40059, 65529]),
    ],
)
def test_device_fine_words_are_rebuilt_after_reference_read(width, up, dc, monkeypatch):
    from contextlib import contextmanager

    from voltlab.acquisition.decoders.adc import single

    ratio = single(1.00016)
    plan = dummy.alternating.alternating_check("SHACV", width, 25, up)
    raw_plan = dummy.alternating.calibrated(plan, ratio)
    assert dummy.alternating.verification(raw_plan, ratio)["dc"] == dc
    assert raw_plan.request != plan.request and raw_plan.channel(COEFF) == plan.channel(COEFF)
    assert dummy.alternating.tables(raw_plan) == dummy.alternating.tables(plan)

    class Instrument:
        def read_calibration(self):
            return ratio, [COEFF]

        def profile(self):
            return 0

    @contextmanager
    def isolated(*a, **kw):
        yield Instrument()

    plans = []
    monkeypatch.setattr(dummy, "isolated", isolated)
    monkeypatch.setattr(dummy, "execute", lambda link, p, *a: plans.append(p))
    trace = {}
    settings = dict(method=plan.method, width=width, up=up, frequency=25)
    dummy.acquire(
        "COM8",
        confirmed=True,
        interval=plan.interval,
        points=plan.count,
        trace=trace,
        internal=settings,
        ready=None,
        received=None,
        cancel=None,
    )
    assert plans == [raw_plan] and trace["dac"] == dict(ratio=ratio, dc=dc)
    with pytest.raises(ValueError):
        dummy.resolve(dict(settings, ratio=1.0))
    for bad in (None, float("nan"), 0.97, 1.03, True, 1.000000000003):
        with pytest.raises(ValueError):
            dummy.alternating.calibrated(plan, bad)
