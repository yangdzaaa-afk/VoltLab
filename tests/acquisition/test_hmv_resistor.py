"""Zero-speed HMV. Exercise both computers against strict memory-only peers."""

from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from itertools import count
from unittest.mock import Mock

import numpy as np
import pytest

from tools.verify.acquisition.hmv_resistor import payload
from tools.verify.acquisition.link_check import main
from voltlab.acquisition import bench_stream, chi660, dummy, ocpt_run
from voltlab.acquisition.checks import hmv_resistor as hm
from voltlab.acquisition.checks import offsets
from voltlab.acquisition.link660 import ADC_PREFIX_QUERY, ADC_RECORD_QUERY, firmware_fields
from voltlab.data.bench import statistics
from voltlab.workflow import sessions
from voltlab.workflow.instrument import InstrumentStream

from .test_calibration import full_record
from .test_dummy import Peer
from .test_offsets import FW, word
from .test_remote_stream import PORT, receive
from .test_sensitivity import steps

ECHO = b"\x55\xaa"


def settings(up=True):
    return dict(method="HMV", up=up, rde_disconnected=True)


class Wire(Peer):
    write_timeout = 0.4

    def __init__(self, plan, control, n, fail):
        self.data = payload(plan)[: 11 * n]
        self.done = 0
        self.n = n
        self.table = False
        self.control = control
        if fail == "status":
            self.data = self.data[:-1] + b"\x01"
        if fail == "large":
            same = (40000 * plan.native.divider).to_bytes(5, "little")
            self.data = self.data[:-11] + same + same + b"\0"
        super().__init__(plan, self.data)
        for i, (frame, reply) in enumerate(self.steps):
            if frame == ECHO + dummy.CHECK:
                self.steps[i] = (ECHO + offsets.CURRENT, word(0.2 if fail == "start" else 0))
                if fail == "start":
                    self.steps = self.steps[: i + 1] + self.steps[-len(plan.finish) :]
                    break
            if frame == ECHO + hm.UPLOAD:
                self.steps[i] = (frame, b"\0" if fail == "wave" else b"W")
                if fail == "wave":
                    self.steps = self.steps[: i + 1] + self.steps[-len(plan.finish) :]
                    break
        d = full_record()
        self.steps = [
            (ECHO + chi660.RATIO_QUERY, (1 << 31).to_bytes(4, "little")),
            (ECHO + ADC_PREFIX_QUERY, d[:4]),
            (ECHO + ADC_RECORD_QUERY, d),
            (ECHO + chi660.PROFILE_QUERY, b"\0"),
            *steps(-8.1, -0.1),
            *self.steps,
        ]

    def write(self, value):
        if len(value) == 400:
            assert self.sent[-1] == hm.UPLOAD and not self.table and value == b"\x00\x80" * 200
            self.table = True
            return len(value)
        if value[:2] == b"\x33\0":
            assert self.table
        return super().write(value)

    def read(self, n):
        value = super().read(n)
        if self.sent and self.sent[-1][:2] == b"\x33\0":
            self.done += len(value)
            if self.done == self.n * 11 and self.n < hm.POINTS:
                self.control.consume(b"S")
        return value


def capture(monkeypatch, up=True, n=hm.POINTS, fail=None):
    p = dummy.resolve(settings(up))
    assert dummy.resistor.supported(p)
    control = bench_stream.Control()
    wire = Wire(p, control, n, fail)
    rows = []

    @contextmanager
    def isolated(name, *, confirmed, trace):
        assert name == PORT and confirmed is True
        trace["firmware"] = firmware_fields(FW)
        try:
            yield chi660.Link(wire, trace)
        finally:
            trace["closed"] = True

    monkeypatch.setattr(dummy, "isolated", isolated)
    monkeypatch.setattr(chi660, "sleep", lambda _: None)
    monkeypatch.setattr(ocpt_run, "sleep", lambda _: None)
    ticks = count()
    monkeypatch.setattr(ocpt_run, "perf_counter", lambda: next(ticks) * 0.001)

    def emit(kind, **fields):
        rows.append(dict(event=kind, **fields))
        control.consume({"hello": b"B", "ready": b"A", "load": b"L"}.get(kind, b"H"))

    result = bench_stream.serve(PORT, p.interval, p.count, control, emit, internal=p.settings())
    assert result == int(bool(fail)), rows[-1]
    assert not wire.steps and rows[-1]["closed"] and rows[-1]["exit_sequence"] == "sent"
    assert [x for x in wire.sent if len(x) >= 4][-2] == hm.RESET
    return p, rows, wire


@pytest.mark.parametrize("up", [True, False])
@pytest.mark.parametrize("n", [1, 5, hm.POINTS])
def test_full_frame_and_early_stop(monkeypatch, up, n):
    p, rows, wire = capture(monkeypatch, up, n)
    assert p.native.divider == 124400 and p.native.speeds == (0.0,) * 200
    assert wire.stops == (0 if n == hm.POINTS else 2)
    trace, samples, specs, keys = receive(
        rows, internal=settings(up), dt=0.5, count=hm.POINTS, stop=n if n < hm.POINTS else None
    )
    assert trace["connection_check"]["passed"] and trace["exit_sequence"] == "sent"
    assert b"".join(x for x, t in samples) == wire.data
    assert b"L" in keys and trace["wave"]["reply"] == 87
    assert specs[0].size == 11 and specs[0].divider == 124400
    assert len(p.native.decode(wire.data)) == n


@pytest.mark.parametrize("fail", ["status", "large", "wave", "start"])
def test_bad_status_or_high_dc_cannot_cancel_out(monkeypatch, fail):
    p, rows, wire = capture(monkeypatch, fail=fail)
    assert rows[-1]["error"]
    if fail in ("wave", "start"):
        assert p.request not in wire.sent and not wire.stops
        assert wire.table == (fail == "wave")
    else:
        assert wire.stops == 2 and rows[-1]["count"] == hm.POINTS
        assert rows[-1]["state"] == "interrupted"


def test_fixed_request_and_rde_gate(monkeypatch):
    for f in (
        dict(rpm=0),
        dict(rpm=1),
        dict(modulation=0),
        dict(width=10),
        dict(up=1),
        dict(rde_disconnected=False),
        dict(rde_disconnected=1),
    ):
        with pytest.raises(ValueError):
            dummy.resolve(dict(settings(), **f))
    with pytest.raises(ValueError):
        dummy.resolve(dict(method="HMV", up=True))
    p = dummy.resolve(settings())
    for wrong in (
        replace(p, request=p.request[:-2] + b"\x01\0"),
        replace(p, native=replace(p.native, table=b"\x01\x80" * 200)),
    ):
        with pytest.raises(ValueError):
            dummy.resistor.supported(wrong)
    for table in [None, b"\x01\x80" * 200, hm.IDLE[:-1], bytes(400)]:
        port = Mock()
        with pytest.raises(ValueError):
            chi660.Link(
                port, {"series": {"spec": {"method": "HMV"}}, "connection_check": {"passed": True}}
            ).request(hm.UPLOAD, table=table, size=1)
        port.write.assert_not_called()
    start = "--port COM8 --baud 115200 --isolated --internal HMV".split()
    flags = "--direction up --stream --rde-disconnected".split()
    stream = Mock(return_value=0)
    monkeypatch.setattr(bench_stream, "stream", stream)
    for args in [
        flags[:-1],
        flags[:2] + flags[3:],
        flags[2:],
        flags + ["--width", "20"],
        flags + ["--points", "13"],
        flags + ["--interval", "1"],
    ]:
        with pytest.raises(SystemExit):
            main(start + args)
    stream.assert_not_called()
    assert main(start + flags) == 0
    stream.assert_called_once_with("COM8", 0.5, 12, internal=settings())


@pytest.mark.parametrize(
    ("event", "key"), [("ready", "dac"), ("load", "connection_check"), ("done", "wave")]
)
def test_unverified_peer(monkeypatch, event, key):
    p, rows, wire = capture(monkeypatch)
    messages = deepcopy(rows)
    row = next(r for r in messages if r["event"] == event)
    row[key] = {}
    with pytest.raises(ValueError):
        receive(messages, internal=settings(), dt=0.5, count=p.count)


def test_storage_includes_both_words_status_and_measured_inputs(monkeypatch, tmp_path):
    p, rows, wire = capture(monkeypatch)
    summary, samples, specs, keys = receive(rows, internal=settings(), dt=0.5, count=p.count)

    def driver(port, **kw):
        assert port == PORT
        kw["trace"].update(summary)
        kw["ready"](specs[0])
        for raw, t in samples:
            kw["received"](raw, t)

    run = InstrumentStream(
        port=PORT,
        confirmed=True,
        interval=0.5,
        points=12,
        settings=dict(mode="raw", basis="raw", area="", shift="", currentSign="record"),
        folder=tmp_path,
        driver=driver,
        remote=True,
        internal=settings(),
    )
    run.start()
    run.thread.join(5)
    assert run.state == "complete", (run.message, run.error)
    items, _, state = sessions.load(run.path, single_input=True)
    name, (kind, x, y, _) = items[0]
    assert state == "complete" and kind == "E" and len(x) == 12
    np.testing.assert_array_equal(x, tuple(p.coordinates()))
    np.testing.assert_array_equal(y, [v.values[0] for _, v in p.native.decode(wire.data)])
    assert name.metadata["零转速表回执"] == summary["wave"]
    assert name.metadata["零转速设置"] == hm.verification(p)
    assert "状态字节" in name.source and not name.source["状态字节"].any()
    raw = b"".join(
        int(name.source[f"原码字节 {a + 1}–{b} / LE"][j]).to_bytes(b - a, "little")
        for j in range(len(x))
        for a, b in [(0, 5), (5, 10), (10, 11)]
    )
    assert raw == wire.data
    result = statistics(items)
    assert result["hmv"] and "resistance" not in result
    assert result["last"] == y[-1] * 1e9 and result["mean"] == np.mean(y) * 1e9
