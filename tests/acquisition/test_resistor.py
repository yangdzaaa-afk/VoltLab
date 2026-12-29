"""Independent load evidence, the second acknowledgement, and fail-closed paths."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace

import pytest

from voltlab.acquisition import bench_stream, chi660, dummy, ocpt_run
from voltlab.acquisition.checks import offsets, resistor
from voltlab.acquisition.link660 import ADC_PREFIX_QUERY, ADC_RECORD_QUERY, firmware_fields

from .test_calibration import full_record
from .test_dummy import Peer
from .test_integrated import settings as ipad
from .test_multistep import settings as step
from .test_offsets import FW, peer, word
from .test_remote_stream import internal_rows, receive
from .test_sensitivity import steps
from .test_sweep_step import settings as ssf

ECHO = b"\x55\xaa"


def pulsed(method):
    return dict(method=method, width=10, phase_ms=50, cycles=5, up=True)


LAUNCH = (69, 70, 71, 81, 82, 85)


def _prepare(monkeypatch, settings, case=None):
    p = dummy.resolve(settings)
    spec = p.channel(dict(zero=0.0, gain=1.0))
    if p.method in dummy.amperometric.MEASURED:
        frames = [
            b"".join((d * (32768 + j)).to_bytes(5, "little") for j, d in enumerate(spec.divisors))
        ] * p.count
    elif p.method == "STEP":
        frames = [(32768 * p.timing.low).to_bytes(4, "little")] * p.count
    elif p.method == "SSF":
        frames = [(32768 * z.divider).to_bytes(4, "little") * z.reads for z in p.positions]
    else:
        frames = [b"\x00\x80" * 2 + (32768 * sum(p.windows)).to_bytes(4, "little")] * p.count
    data = full_record()
    begin = [
        (ECHO + chi660.RATIO_QUERY, (1 << 31).to_bytes(4, "little")),
        (ECHO + ADC_PREFIX_QUERY, data[:4]),
        (ECHO + ADC_RECORD_QUERY, data),
        (ECHO + chi660.PROFILE_QUERY, b"\x00"),
    ]
    samples = {
        "sign": (8.1, 0.1),
        "response": (-7.8, -0.1),
        "clip": (-9.5, -0.1),
        "levels": (-8.2, -0.2),
        "deviation": (-6, -0.1),
        "resistance": (-7.915, -0.1),
    }.get(case, (-8.1, -0.1))
    pre = peer("deviation").steps if case == "offset" else steps(*samples)
    port = Peer(p, b"".join(frames))
    tail = port.steps
    index = next(i for i, (cmd, _) in enumerate(tail) if cmd == ECHO + dummy.CHECK)
    tail[index] = (ECHO + offsets.CURRENT, word(0.02 if case == "zero" else 0))
    end = tail[-len(p.finish) :]
    if case in ("zero", "decline", "stop"):
        tail = tail[: index + 1] + end
    if case == "truncated":
        tail = tail[:index] + [(ECHO + offsets.CURRENT, b"\0")]
    if case in ("sign", "response", "clip", "levels", "deviation", "resistance", "offset"):
        tail = []
    port.steps = begin + pre + tail
    trace = {}

    @contextmanager
    def isolated(name, *, confirmed, trace):
        assert name == "COM8" and confirmed is True
        trace["firmware"] = firmware_fields(FW)
        try:
            yield chi660.Link(port, trace)
        finally:
            trace["closed"] = True

    monkeypatch.setattr(dummy, "isolated", isolated)
    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    monkeypatch.setattr(ocpt_run, "sleep", lambda _: None)
    accepted = []
    actual = []

    def gate(result):
        assert not any(s["slot"] in (2, 12, *LAUNCH) for s in trace["steps"])
        accepted.append(resistor.recheck(result, spec))
        return case not in ("stop", "decline")

    def run():
        dummy.acquire(
            "COM8",
            confirmed=True,
            internal=settings,
            interval=p.interval,
            points=p.count,
            trace=trace,
            ready=lambda s: None,
            received=lambda raw, t: actual.append(raw),
            cancel=lambda: bool(accepted) and case == "stop",
            load_gate=gate,
        )

    return run, trace, port, accepted, actual, frames


@pytest.mark.parametrize(
    "settings",
    [step, ipad, ssf, lambda: pulsed("DDPA"), lambda: pulsed("DPA"), lambda: pulsed("TPA")],
    ids=["STEP", "IPAD", "SSF", "DDPA", "DPA", "TPA"],
)
@pytest.mark.parametrize(
    "case",
    [
        None,
        "zero",
        "sign",
        "response",
        "clip",
        "levels",
        "deviation",
        "resistance",
        "offset",
        "truncated",
        "decline",
        "stop",
    ],
)
def test_real_driver_on_synthetic_link(monkeypatch, settings, case):
    run, trace, port, accepted, actual, frames = _prepare(monkeypatch, settings(), case)
    if case in (None, "stop"):
        run()
    else:
        with pytest.raises(IOError):
            run()
    assert not port.steps and trace["closed"]
    assert (trace["exit_sequence"] == "sent") == (case != "truncated")
    assert bool(accepted) == (case in (None, "decline", "stop"))
    slots = [s["slot"] for s in trace["steps"]]
    assert not {2, 12}.intersection(slots)
    assert sum(slot in LAUNCH for slot in slots) == int(case is None)
    if case is None:
        assert trace["connection_check"] == accepted[0] and accepted[0]["passed"]
        assert accepted[0]["resistance_ohm"] == pytest.approx(1000, abs=0.001)
        assert actual == frames
    else:
        assert not actual
        if case == "stop":
            assert trace["series"]["state"] == "cancelled"


@pytest.mark.parametrize(
    "case",
    [
        "missing",
        "duplicate",
        "wrong",
        "legacy",
        "raw",
        "late",
        "extra",
        "adc",
        "bool",
        "initial",
        "changed",
        "exact",
    ],
)
def test_no_acknowledgement_without_verified_load(monkeypatch, case):
    s = step()
    p = dummy.resolve(s)
    rows = deepcopy(
        internal_rows(monkeypatch, s, p.interval, p.count, (32768 * p.timing.low).to_bytes(4, "little"))
    )
    # The pipe deserializes each message independently.
    rows[-1] = deepcopy(rows[-1])
    check = rows[2]["connection_check"]
    if case == "missing":
        rows.pop(2)
    if case == "duplicate":
        rows.insert(3, deepcopy(rows[2]))
    if case == "wrong":
        check["resistance_ohm"] = 1002.0
    if case == "legacy":
        rows[2]["connection_check"] = dict(raw=32768 * 50000, passed=True)
    if case == "raw":
        check["pair"][0] += 50000
    if case == "late":
        rows[3], rows[2] = rows[2], rows[3]
    if case == "extra":
        check["slot"] = 2
    if case == "adc":
        check["words"][0] += 5000
    if case == "bool":
        check["passed"] = 1
    if case == "initial":
        check["initial"] = True
    if case == "changed":
        rows[-1]["connection_check"]["initial"] += 10000

    def take():
        return receive(rows, internal=s, dt=p.interval, count=p.count)

    if case == "exact":
        trace, points, specs, keys = take()
        assert (
            keys == [b"B", b"A", b"L"] and trace["connection_check"] == check and len(points) == p.count
        )
    else:
        with pytest.raises(ValueError):
            take()


@pytest.mark.parametrize("stage", ["hello", "opening", "ready", "recording"])
def test_early_or_replayed_approval_is_invalid(stage):
    ctl = bench_stream.Control()
    ctl.stage = stage
    ctl.consume(b"L")
    assert ctl.cancel() and not ctl.load.is_set()


def test_rebuilt_plan_required_before_any_probe():
    p = dummy.resolve(step())
    assert resistor.supported(p)
    for damaged in (replace(p, mv=3), replace(p, request=p.request[:-1]), replace(p, setup=p.setup[1:])):
        with pytest.raises(ValueError):
            resistor.supported(damaged)
    assert not resistor.supported(dummy.amperometry(0, 0.1, 3))


@pytest.mark.parametrize("condition", ["ok", "cancel", "heartbeat", "eof", "duplicate", "bad"])
def test_control_waits_for_confirmation_before_first_frame(monkeypatch, condition):
    ticks = [0.1]
    monkeypatch.setattr(bench_stream, "monotonic", lambda: ticks[0])
    p = dummy.resolve(step())
    _, _, port, _, _, _ = _prepare(monkeypatch, step(), "stop" if condition != "ok" else None)
    ctl = bench_stream.Control()
    events = []

    def emit(kind, **fields):
        events.append(dict(event=kind, **fields))
        if kind == "hello":
            ctl.consume(b"B")
        elif kind == "ready":
            ctl.consume(b"A")
        elif kind == "load":
            if condition in ("ok", "duplicate"):
                ctl.consume(b"L")
            if condition == "cancel":
                ctl.consume(b"S")
            if condition == "duplicate":
                ctl.consume(b"L")
            if condition == "eof":
                ctl.consume(b"")
            if condition == "heartbeat":
                ticks[0] += 3.2
            if condition == "bad":
                ctl.consume(b"A")

    result = bench_stream.serve("COM8", p.interval, p.count, ctl, emit, internal=p.settings())
    assert [e["event"] for e in events[:3]] == ["hello", "ready", "load"]
    assert (
        events[-1]["event"] == "done" and events[-1]["closed"] and events[-1]["exit_sequence"] == "sent"
    )
    assert not port.steps
    if condition == "ok":
        assert result == 0 and events[-1]["count"] == p.count and events[-1]["state"] == "complete"
    else:
        assert result == int(condition != "cancel")
        assert events[-1]["count"] == 0 and all(e["event"] != "point" for e in events)
        assert not any(int.from_bytes(buf[:2], "little") == 82 for buf in port.sent if len(buf) > 1)


@pytest.mark.parametrize("target", ["zero", "first", "second"])
def test_operator_cancellation_during_proof_prevents_primary_request(monkeypatch, target):
    _, _, port, _, _, _ = _prepare(monkeypatch, step())
    p = dummy.resolve(step())
    trace = {}
    cut = {"zero": 4 + 19, "first": 4 + 42, "second": 4 + 48}[target]
    if target == "zero":
        port.steps = port.steps[:cut] + [
            (ECHO + pkt, b"") for pkt, _ in (*offsets.SWITCH_OUT, *offsets.RESTORE)
        ]
    else:
        from voltlab.acquisition.checks import sensitivity

        if target == "first":
            cut += 3
        port.steps = port.steps[:cut] + [
            (ECHO + pkt, b"") for pkt, _ in (*sensitivity.RESTORE, *offsets.RESTORE)
        ]
    dummy.acquire(
        "COM8",
        confirmed=True,
        internal=p.settings(),
        interval=p.interval,
        points=p.count,
        ready=lambda s: None,
        received=lambda raw, t: pytest.fail("unexpected sample"),
        trace=trace,
        cancel=lambda: len(trace["steps"]) >= cut,
    )
    assert not port.steps and trace["closed"] and trace["exit_sequence"] == "sent"
    assert trace["series"]["state"] == "cancelled"
    assert all(s["slot"] not in (2, 12, 82) for s in trace["steps"])
