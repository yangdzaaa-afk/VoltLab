"""Detached ECN input. Match the device script, remote events and durable channels."""

import json
from contextlib import contextmanager
from copy import deepcopy
from io import BytesIO
from itertools import count
from unittest.mock import Mock

import numpy as np
import pytest

from tools.verify.acquisition.link_check import main
from tools.verify.acquisition.replies import Replies
from voltlab.acquisition import bench_stream, chi660, ocpt_run, remote_stream
from voltlab.acquisition import noise_input as e
from voltlab.acquisition.calibration import converter_fields
from voltlab.acquisition.link660 import ADC_PREFIX_QUERY, ADC_RECORD_QUERY, firmware_fields
from voltlab.data.noise import statistics
from voltlab.workflow import sessions
from voltlab.workflow.instrument import InstrumentStream
from voltlab.workflow.pipeline import prepare

from .test_calibration import full_record
from .test_offsets import FW, peer

ECHO = b"\x55\xaa"


class Wire(Replies):
    stops = 0

    def write(self, value):
        if value == b"\x1b":
            self.stops += 1
            return 1
        return super().write(value)


def wire(monkeypatch, p, case=None):
    data = full_record()
    coeff = converter_fields(data[:4], data)["rows"][0]
    spec = p.channel(coeff)
    setup, request, tail = p.sequence(coeff)
    start = [
        (ECHO + chi660.RATIO_QUERY, (1 << 31).to_bytes(4, "little")),
        (ECHO + ADC_PREFIX_QUERY, data[:4]),
        (ECHO + ADC_RECORD_QUERY, data),
        (ECHO + chi660.PROFILE_QUERY, b"\0"),
    ]
    raw = [((32768 + i % 13 - 6) * spec.divider + i).to_bytes(5, "little") for i in range(p.count)]
    if case == "overload":
        raw[3] = (40000 * spec.divider).to_bytes(5, "little")
    if case == "invalid":
        raw[2] = b"\xff" * 5
    if case == "partial":
        raw = raw[:3] + [raw[3][:2]]
    if case == "extra":
        raw.append(b"\0")
    steps = start + peer("deviation" if case == "offset" else None).steps
    if case not in ("offset", "refused", "lost"):
        steps.extend((ECHO + command, b"") for command, _ in setup)
        steps.append((ECHO + request, b"".join(raw)))
        steps.extend((ECHO + command, b"") for command, _ in tail)
    port = Wire(steps)

    @contextmanager
    def isolated(name, *, confirmed, trace):
        assert name == "COM8" and confirmed is True
        trace["firmware"] = firmware_fields(FW)
        try:
            yield chi660.Link(port, trace)
        finally:
            trace["closed"] = True

    ticks = count()
    monkeypatch.setattr(e, "isolated", isolated)
    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    monkeypatch.setattr(ocpt_run, "sleep", lambda _: None)
    monkeypatch.setattr(ocpt_run, "perf_counter", lambda: next(ticks) * 0.002)
    return port, spec, raw


@pytest.mark.parametrize("dt", e.INTERVALS)
@pytest.mark.parametrize("duration", e.DURATIONS)
def test_acquire_detached_current_without_waveform(monkeypatch, dt, duration):
    plan = e.CurrentInput(dt, round(duration / dt))
    port, spec, raw = wire(monkeypatch, plan)
    trace, seen, received, confirmed = {}, [], [], []

    def gate(report):
        assert trace["exit_sequence"] == "sent"
        assert not any(s["slot"] == 30 for s in trace["steps"])
        confirmed.append(e.recheck(report, spec))
        return True

    e.acquire(
        "COM8",
        confirmed=True,
        interval=dt,
        points=plan.count,
        trace=trace,
        ready=seen.append,
        received=lambda a, t: received.append(a),
        cancel=lambda: False,
        load_gate=gate,
    )
    assert trace["closed"] and trace["exit_sequence"] == "sent"
    assert trace["series"]["state"] == "complete" and trace["stop"]["excess_bytes"] == 0
    assert not any(s["slot"] in (2, 12, 50, 51) for s in trace["steps"][-37:])
    assert [s["slot"] for s in trace["steps"]].count(30) == 1
    assert not port.steps and port.stops == 2
    assert seen == [spec] and received == raw and len(confirmed) == 1 and confirmed[0]["passed"]


def streamed(monkeypatch, case=None):
    plan = e.CurrentInput(0.25, 40)
    port, spec, raw = wire(monkeypatch, plan, case)
    control = bench_stream.Control()
    rows = []

    def emit(kind, **kw):
        rows.append(deepcopy(dict(event=kind, **kw)))
        if kind == "hello":
            control.consume(b"B")
        elif kind == "ready":
            control.consume(b"A")
        elif kind == "load":
            control.consume(b"S" if case == "refused" else b"" if case == "lost" else b"L")
        elif kind == "point" and len(rows) == 6 and case == "stop":
            control.consume(b"S")

    code = bench_stream.serve("COM8", 0.25, 40, control, emit, noise_current=True)
    assert rows[-1]["closed"] is True and rows[-1]["exit_sequence"] == "sent"
    assert not port.steps
    return code, rows, port


def consume(rows, *, noise_current=True, keys=None, trace=None, received=None, ready=None, cancel=None):
    channel = Mock(stdout=BytesIO(b"".join(json.dumps(row).encode() + b"\n" for row in rows)))
    channel.wait.return_value = 0
    if keys is not None:
        channel.stdin.write.side_effect = lambda k: keys.append(k) or 1
    else:
        channel.stdin.write.return_value = 1
    remote_stream.receive(
        channel,
        "COM8",
        interval=0.25,
        points=40,
        trace={} if trace is None else trace,
        ready=ready or Mock(),
        received=received or Mock(),
        cancel=cancel or (lambda: False),
        noise_current=noise_current,
    )


def test_stream_to_file_recheck_signs_and_statistics(tmp_path, monkeypatch):
    code, events, port = streamed(monkeypatch)
    assert not code and port.stops == 2
    assert [row["event"] for row in events] == ["hello", "ready", "load"] + ["point"] * 40 + ["done"]
    keys = []

    def driver(port, *, confirmed, interval, points, noise_current, **kw):
        assert port == "COM8" and confirmed and noise_current and interval == 0.25 and points == 40
        consume(events, noise_current=noise_current, keys=keys, **kw)

    run = InstrumentStream(
        port="COM8",
        confirmed=True,
        interval=0.25,
        points=40,
        noise_current=True,
        folder=tmp_path,
        driver=driver,
        remote=True,
        settings=dict(mode="raw", currentSign="record", limit=100),
    )
    run.start()
    run.thread.join(4)
    assert run.state == "complete", (run.error, run.message)
    assert [k for k in keys if k != b"H"] == [b"B", b"A", b"L"]
    items, opts, state = sessions.load(run.path)
    assert len(items) == 1 and state == "complete" and opts["capture"]["origin"] == "isolated"
    label, (kind, x, y, _) = items[0]
    assert label.technique == "ECN" and kind == "t" and not label.metadata.get("内置电阻")
    assert label.metadata["启动检查"] == events[2]["connection_check"]
    np.testing.assert_array_equal(x, np.arange(1, 41) * 0.25)
    np.testing.assert_array_equal(y, -label.source["方向设置前电流 / A"])
    assert label.source["接收累积电量 / C"][-1] == np.cumsum(-y.astype("f") * 0.25, dtype="f")[-1]
    assert all(
        int(value).to_bytes(5, "little").hex() == row["raw"]
        for value, row in zip(label.source[run.raw_key], events[3:-1], strict=True)
    )
    assert statistics(items)["n"] == 40 and not statistics(items)["paired"]
    view = prepare(items, opts)
    assert view[1] and view.noise["detached"] is True
    assert "氧化为正电量 " in view[2][0] and "方向设置前电量 " in view[2][0]


@pytest.mark.parametrize(
    "case,n",
    [
        ("offset", 0),
        ("refused", 0),
        ("lost", 0),
        ("partial", 3),
        ("extra", 40),
        ("overload", 3),
        ("invalid", 2),
        ("stop", 3),
    ],
)
def test_never_claim_completion_on_failure(monkeypatch, case, n):
    code, rows, port = streamed(monkeypatch, case)
    assert (code == 0) == (case in ("refused", "stop"))
    assert rows[-1]["state"] != "complete" and rows[-1]["count"] == n
    assert port.stops == (2 if n else 0)
    if not n:
        assert not any(v.startswith(b"\x1e\0") for v in port.sent)
    if case == "partial":
        assert rows[-1]["stop"]["partial_bytes"] == 2
    if case == "lost":
        assert rows[-1]["reason"] == "eof"
    if case == "offset":
        assert not rows[-1]["connection_check"]["passed"]


def test_reject_changed_inputs_before_acknowledgement(monkeypatch):
    _, rows, _ = streamed(monkeypatch)
    for k in (
        "header",
        "spec",
        "coeff",
        "offsets",
        "claimed",
        "order",
        "method",
        "final",
        "payload",
        "count",
    ):
        events = deepcopy(rows)
        if k == "header":
            events[0].pop("noise_current")
        if k == "spec":
            events[1]["spec"]["divider"] += 1
        if k == "coeff":
            events[2]["connection_check"]["words"][1] += 99999999
        if k == "offsets":
            events[2]["connection_check"]["offsets"][2] = 0
        if k == "claimed":
            events[2]["connection_check"]["passed"] = 1
        if k == "order":
            events.pop(2)
        if k == "final":
            events[-1]["connection_check"]["offsets"][1] += 10
        if k == "payload":
            events[4]["raw"] = "fffffffffe"
        if k == "count":
            events[-1]["count"] -= 1
        keys = []
        with pytest.raises((ValueError, IOError)):
            consume(events, noise_current=k != "method", keys=keys)
        if k not in ("final", "payload", "count"):
            assert b"L" not in keys
    with pytest.raises(ValueError):
        e.resolve(True, {"method": "ECN"}, 0.25, 40)


@pytest.mark.parametrize(
    "tail",
    [
        "",
        "--stream --internal CV",
        "--stream --ocpt",
        "--stream --rde-disconnected",
        "--stream --width 15",
        "--stream --stop-after 3",
    ],
)
def test_cli_isolated_stream_only(tail):
    with pytest.raises(SystemExit):
        main(
            (
                "--isolated --port COM8 --baud 115200 --ecn-current --interval .25 --points 40 " + tail
            ).split()
        )


@pytest.mark.parametrize(
    "dt,n", [(0.01, 1000), (0.25, 2), (0.25, 39), (1, 10), (0.25, 40.0), (0.125, True), (0.1, 10000)]
)
def test_only_the_verified_duration_and_sampling_pairs(dt, n):
    with pytest.raises(ValueError):
        e.CurrentInput(dt, n)


def test_desktop_current_keeps_its_physical_units_and_refuses_other_modes(tmp_path, monkeypatch):
    from voltlab.desktop.app import Api
    from voltlab.desktop.controllers import capture

    monkeypatch.delenv("VOLTLAB_STATION", raising=False)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    port, spec, raw = wire(monkeypatch, e.CurrentInput(0.25, 40))
    api = Api()
    payload = dict(
        port="COM8",
        confirmed=True,
        interval=0.25,
        points=40,
        noiseCurrent=True,
        options=dict(
            ref=dict(kind="ag3", ph=7, temp=25), area="3.1", basis="rhe", currentSign="cathodic"
        ),
    )
    try:
        assert not api.call("instrumentSpot", payload)["ok"]
        for override in (
            dict(confirmed=1),
            dict(points=10),
            dict(internal=dict(method="i-t", mv=5)),
            dict(plotMode="raw"),
        ):
            assert not api.call("instrumentStart", payload | override)["ok"]
        assert not port.sent
        result = api.call("instrumentStart", payload)
        assert result["ok"], result
        run = api._session
        run.thread.join(4)
        assert run.state == "complete", run.error
        final = api.call("end", None)
        assert final["ok"] and final["value"]["points"] == len(raw)
        items, opts, status = sessions.load(run.path)
        assert status == "complete" and opts["currentSign"] == "record" and not opts.get("area")
        assert opts.get("ref") is None and opts.get("mode") == "raw"
        label, (kind, t, y, _) = items[0]
        assert label.technique == "ECN" and kind == "t" and label.metadata["断夹电流输入"]
        np.testing.assert_array_equal(y, -label.source["方向设置前电流 / A"])
        assert prepare(items, opts).noise["detached"] is True
        assert port.stops == 2 and not port.steps
    finally:
        api._shutdown()
