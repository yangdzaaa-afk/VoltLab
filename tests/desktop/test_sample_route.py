"""Editor -> sample binding -> real protocol Link -> calibrated VLT; no serial."""

import struct
from contextlib import contextmanager
from threading import Event

import numpy as np
import pytest

from voltlab.acquisition import chi660, dummy, ocpt_run
from voltlab.acquisition import sample_route as binding_route
from voltlab.acquisition.link660 import (
    ADC_PREFIX_QUERY,
    ADC_RECORD_QUERY,
    VERSION_QUERY,
    _firmware,
    exchange,
)
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments import sample_route
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.workflow import sessions


def design():
    f = {k: FIELDS[k][1] for k in METHODS["it"][1]}
    f.update(ei="0.55", qt="0", duration="1.2", dt="0.1", sens="0.001")
    return dict(
        name="sample",
        tech="it",
        basis="rhe",
        fields=f,
        area="0.25",
        ref={"kind": "total", "offset": "0.3"},
    )


class Wire:
    """Finite synthetic USB transcript. Exact command sequence, no live port."""

    def __init__(self, native, count, fault):
        self.timeout = self.write_timeout = 0.11
        self.data = bytearray()
        self.events = []
        self.fault = fault
        self.at = 0
        self.index = 0
        self.started = self.in_quiet = self.monitor_filter = False
        self.quiet_fault = None
        self.monitored = 0
        self.ready = Event()
        self.release = Event()
        fw = bytes(16) + (2202).to_bytes(2, "big") + bytes([2, 2, 1, 0, 1, 1, 0, 0])
        self.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (VERSION_QUERY, fw)])
        z = 32768 * 50000
        cal = struct.pack(
            "<18I",
            *(
                [z] * 4
                + [round(32768 * 1.9 * 50000), round(32768 * 1.96 * 50000)] * 2
                + [32768, 16384]
                + [z] * 8
            ),
        )

        def tx(pkt, reply=b""):
            self.events.extend([(b"\x55", b"\x55"), (b"\xaa", b"\xaa"), (pkt, reply)])

        tx(chi660.RATIO_QUERY, (1 << 31).to_bytes(4, "little"))
        tx(ADC_PREFIX_QUERY, cal[:4])
        tx(ADC_RECORD_QUERY, cal)
        tx(chi660.PROFILE_QUERY, b"\x00")
        for k, v in ((1, ()), (93, (0,)), (94, (0,)), (95, (0,)), (92, (1,)), (91, (1,))):
            tx(ocpt_run._packet(k, *v))
        switch = 18 if native.timing.mode in (42, 44, 45, 46, 54) else 17
        for pkt, _ in (*native.setup[:switch], (ocpt_run._packet(2), 17), *native.setup[switch:]):
            reply = (
                round((32768 - 0.25 * 32768 / 10) * 50000).to_bytes(4, "little")
                if pkt == dummy.CHECK
                else b""
            )
            tx(pkt, reply)
        pair = native.timing.mode in (22, 24, 25)
        # Sweep peers supply their own range-tagged and grouped words.
        width = native.timing.mode - 20 if pair else native.timing.mode
        if switch == 18:
            count = 0
        div = 1 if width == 2 else native.timing.low + 65536 * native.timing.high
        self.words = [int((32768 + i * 20) * div).to_bytes(width, "little") for i in range(count)]
        if fault == "overcurrent":
            self.words[4] = int(60000 * div).to_bytes(width, "little")
        if pair:
            self.words = [
                word + ((33523 - i % 1510) * div).to_bytes(width, "little")
                for i, word in enumerate(self.words)
            ]
        self.primary = native.request
        tx(self.primary)
        self.events.extend([(b"\x1b", b""), (b"\x1b", ocpt_run.MARKER)])
        self.finish_at = len(self.events)
        for pkt, _ in native.finish:
            tx(pkt)
        if fault == "exit":
            self.events[-1] = (b"invalid exit", b"")

    @property
    def in_waiting(self):
        return len(self.data)

    def write(self, pkt):
        assert self.at < len(self.events)
        want, reply = self.events[self.at]
        if self.in_quiet and want[:2] == b"\x06\x00" and len(pkt) > 1:
            if pkt == ocpt_run._packet(7, 0, 9999):
                self.monitored += 1
                count = {"current": 40000, "corrupt": 65536}.get(self.quiet_fault, 32780)
                raw = b"\x01" if self.quiet_fault == "partial" else (count * 9999).to_bytes(4, "little")
                self.data.extend(raw)
                self.at -= 2  # Next read or filter request starts with 55/AA.
                self.ready.set()
                return len(pkt)
            if pkt == ocpt_run._packet(1):
                self.at = self.finish_at + 2
                want, reply = self.events[self.at]
            self.in_quiet = False
        if pkt != want:
            raise IOError("wire mismatch")
        self.at += 1
        self.data.extend(reply)
        if self.monitor_filter and len(pkt) > 1:
            assert pkt[:2] == bytes([6, 0]) and pkt[-2:] == bytes([5, 0])
            self.in_quiet = True
            self.monitor_filter = False
        if pkt == ocpt_run._packet(5, 32768, 0):
            self.monitor_filter = True
        if pkt == self.primary:
            self.started = True
            self.streaming = True
        elif pkt == b"\x1b":
            self.streaming = False
        return len(pkt)

    def read(self, size):
        if not self.data and getattr(self, "streaming", False) and self.index < len(self.words):
            if self.index == 4 and self.fault == "stop":
                self.ready.set()
                self.release.wait(0.05)
                if not self.release.is_set():
                    return b""
            self.data.extend(self.words[self.index])
            self.index += 1
        out = bytes(self.data[:size])
        del self.data[:size]
        return out


class Replay(binding_route.Binding):
    origin = "sample-transport-replay"

    def __init__(self, row, fault):
        native, program, _ = sample_route.resolve(row)
        self.wire = Wire(native, program["points"], fault)

    def review(self, row, program):
        return dict(
            maxCurrentA=0.001,
            minPotentialV=-0.5,
            maxPotentialV=0.8,
            connection="synthetic sample terminal contract, not hardware",
            startupToleranceV=0.05,
        )

    @contextmanager
    def open(self, port, *, row, envelope, trace):
        assert port == "COM8"
        try:
            exchange(self.wire)
            trace["firmware"] = _firmware(self.wire)
            yield chi660.Link(self.wire, trace)
        finally:
            trace["closed"] = True


def call(api, key, payload=None):
    reply = api.call(key, payload)
    assert reply["ok"], reply
    return reply["value"]


@pytest.mark.parametrize(
    ("fault", "dt_us"),
    [(fault, 100_000) for fault in (None, "stop", "overcurrent", "exit")]
    + [(None, 350), ("stop", 950), ("overcurrent", 1000), ("exit", 6800), (None, 10_000), (None, 10_001)],
)
def test_sample_editor_vlt(monkeypatch, tmp_path, fault, dt_us):
    api = Api()
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    row = design()
    row["fields"].update(dt=str(dt_us / 1_000_000), duration=str(12 * dt_us / 1_000_000))
    assert sample_route.SCOPE not in call(api, "instrumentPlanTargets", {"method": "it"})
    binding = Replay(row, fault)
    api._capture.sample_binding = binding
    try:
        assert sample_route.SCOPE in call(api, "instrumentPlanTargets", {"method": "it"})
        review = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        assert review["raw"]["ei"] == "0.25" and review["program"]["points"] == 12
        assert not binding.wire.at
        result = call(
            api,
            "instrumentPlanStart",
            dict(token=review["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        run = api._session
        if fault == "stop":
            assert binding.wire.ready.wait(10)
            run.request_stop()
        run.thread.join(15)
        assert not run.thread.is_alive()
        end = call(api, "end", dict(record=result["record"]))
        expected = 12 if fault in (None, "exit") else 4
        assert end["state"] == (
            "complete" if fault is None else "stopped" if fault == "stop" else "error"
        ), run.error
        assert end["points"] == expected, run.error
        if fault is None:
            assert not run.error
        if fault in ("overcurrent", "exit"):
            assert run.error
        items, settings, state = sessions.load(run.path)
        name, (_, x, y, _) = items[0]
        assert name.metadata["实验方案"] == row
        assert settings["conditionsFrom"] == row
        assert name.metadata["样品采集核查"]["connection_check"]["target_V"] == 0.25
        assert settings["capture"]["origin"] == "sample-transport-replay"
        assert np.array_equal(x, np.arange(1, expected + 1) * dt_us / 1_000_000)
        if dt_us <= 10_000:
            assert run.width == 2
            assert y[0] == 0 and y[1] > 0
        assert np.array_equal(name.source["方案折算电流密度 / (mA/cm²)"], y * 4000)
        assert np.array_equal(
            name.source[f"原码字节 1–{run.width} / LE"],
            [int.from_bytes(w, "little") for w in binding.wire.words[:expected]],
        )
        assert state == ("complete" if fault is None else "stopped" if fault == "stop" else "incomplete")
        assert name.metadata["硬件验收"] is False
        assert not api.call(
            "instrumentPlanStart",
            dict(token=review["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )["ok"]
    finally:
        binding.wire.release.set()
        api._shutdown()


def test_production_binding_requires_a_reviewed_profile_and_uses_shared_lease(monkeypatch):
    from contextlib import contextmanager

    assert not binding_route.available(binding_route.Binding())
    with pytest.raises(ValueError):
        binding_route.LocalBinding(None)
    row = design()
    _, program, _ = sample_route.resolve(row)
    profile = binding_route.LocalProfile(
        "COM8", "validated by fixture test only", "unit-test-evidence", 0.001, -0.5, 0.8, 0.05, "SYNTHETIC-USB-ID"
    )
    binding = binding_route.LocalBinding(profile)
    envelope = sample_route.checked(binding, row, program)
    calls = []

    @contextmanager
    def transport(port, *, trace, expected_usb_serial):
        assert expected_usb_serial == "SYNTHETIC-USB-ID"
        calls.append(port)
        yield object()

    monkeypatch.setattr(binding_route, "_local_link", transport)
    with pytest.raises(ValueError, match="端口"):
        binding.open("COM9", row=row, envelope=envelope, trace={})
    assert not calls
    trace = {}
    with binding.open("COM8", row=row, envelope=envelope, trace=trace):
        assert trace["sample_profile"]["evidence"] == "unit-test-evidence"
    assert calls == ["COM8"]


@pytest.mark.parametrize(("interval", "fault"), [(1, None), (50, "stop"), (50, "exit")])
def test_sample_live_durable_prefix_and_history(monkeypatch, tmp_path, interval, fault):
    """Ordinary editor bridge, shared local binding, real writer, memory USB only."""
    from time import monotonic, sleep

    from voltlab.workflow.sessions import Recorder

    row = design()
    row["name"] = "催化剂 A · 第 3 次"
    scales = {None: "2", "stop": "3", "exit": "1"}[fault]
    row["fields"].update(dt=str(interval), duration=str(interval * 130), scales=scales)
    native, program, _ = sample_route.resolve(row)
    checkpoints = {n: (Event(), Event()) for n in (3, 4, 127)}

    class PausedWire(Wire):
        def read(self, size):
            if not self.data and getattr(self, "streaming", False) and self.index in checkpoints:
                arrived, resume = checkpoints[self.index]
                arrived.set()
                if not resume.wait(0.01):
                    return b""
            return super().read(size)

    wire = PausedWire(native, program["points"], fault if fault == "exit" else None)
    binding = binding_route.LocalBinding(
        binding_route.LocalProfile("COM8", "memory link only", "test evidence", 0.001, -0.5, 0.8, 0.05, "TEST-STREAM")
    )

    @contextmanager
    def transport(port, *, trace, expected_usb_serial):
        assert (port, expected_usb_serial) == ("COM8", "TEST-STREAM")
        exchange(wire)
        trace["firmware"] = _firmware(wire)
        try:
            yield chi660.Link(wire, trace)
        finally:
            trace["closed"] = True

    monkeypatch.setattr(binding_route, "_local_link", transport)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    api = Api(sample_binding=binding)

    # Deliberately hold one writer call while real ADC callbacks continue.
    # A callback writing SQLite would stall the link at point 4.
    block_next, writer_entered, release_writer = (Event() for _ in range(3))
    write = Recorder.write

    def delayed_write(self, *args, **kwargs):
        if block_next.is_set() and not writer_entered.is_set():
            writer_entered.set()
            assert release_writer.wait(5)
        return write(self, *args, **kwargs)

    monkeypatch.setattr(Recorder, "write", delayed_write)
    try:
        review = call(api, "instrumentPlanReview", dict(row=row, scope="sample"))
        start = call(
            api,
            "instrumentPlanStart",
            dict(token=review["token"], scope="sample", port="COM8", confirmed=True, paper={}),
        )
        run = api._session

        def durable(n):
            deadline = monotonic() + 1
            while monotonic() < deadline:
                if (
                    run.path.exists()
                    and sessions.describe(run.path)["points"] == n
                    and run.view()[1]["points"] == n
                ):
                    return
                sleep(0.01)
            assert False, (n, run.count, run.counts, run.error)

        assert checkpoints[3][0].wait(10)
        durable(3)
        view = call(api, "poll", dict(points=3, revision=0, record=start["record"]))
        if scales == "1":
            assert "scaleView" not in view
        else:
            monitor = view["scaleView"]
            assert monitor["fractions"] == [0.01, 0.1, 1][: int(scales)]
            assert monitor["fullScale"] == 0.01 and monitor["limits"] == [0.0, 130 * interval]
            assert monitor["x"] == [interval * n for n in (1, 2, 3)]
            assert np.array_equal(monitor["y"], run.view()[0][0][1][2])
        block_next.set()
        checkpoints[3][1].set()
        assert checkpoints[4][0].wait(1)
        assert writer_entered.wait(1)
        checkpoints[4][1].set()
        assert checkpoints[127][0].wait(1)
        assert wire.index == 127 and run.count == 127
        assert sessions.describe(run.path)["points"] == 3
        release_writer.set()
        durable(127)
        if fault == "stop":
            run.request_stop()
        else:
            checkpoints[127][1].set()
        run.thread.join(10)
        assert not run.thread.is_alive(), run.error
        end = call(api, "end", dict(record=start["record"]))
        expected = 127 if fault == "stop" else 130
        expected_state = "stopped" if fault == "stop" else "incomplete" if fault == "exit" else "complete"
        assert end["points"] == expected
        assert end["state"] == ("error" if fault == "exit" else expected_state)
        items, options, state = sessions.load(run.path)
        name, (_, times, _, _) = items[0]
        assert state == expected_state
        assert options["sample"] == row["name"] and options["conditionsFrom"] == row
        assert str(name).startswith(row["name"] + " · i-t")
        assert np.array_equal(times, np.arange(1, expected + 1) * interval)
        assert np.array_equal(
            name.source[f"原码字节 1–{run.width} / LE"],
            [int.from_bytes(w, "little") for w in wire.words[:expected]],
        )
        assert name.metadata["硬件验收"] is False
        summary = sessions.describe(run.path)
        assert summary["sample"] == summary["plan"] == row["name"]
        assert summary["expected"] == 130 and summary["points"] == expected
        assert summary["closed"] is True
        assert summary["exitSent"] is (fault != "exit")
        assert summary["integrity"]["plan"] == ("short" if fault == "stop" else "matched")
        assert summary["integrity"]["device"]["exit"] == ("unconfirmed" if fault == "exit" else "sent")
        assert options["capture"]["origin"] == "sample-usb"
    finally:
        release_writer.set()
        for _, resume in checkpoints.values():
            resume.set()
        api._shutdown()


def test_it_form_range_does_not_silently_change_sampling_or_confuse_storage():
    row = design()
    for duration, dt, count in [
        (604800, 1, 604800),
        (2592000, 1, 2592000),
        (10000000, 50, 200000),
        (10000000, 2, 5000000),
    ]:
        row["fields"].update(duration=str(duration), dt=str(dt))
        native, program, audit = sample_route.resolve(row)
        assert native.timing.count == program["points"] == count
        assert audit["operationalPlan"]["fields"]["dt"] == str(dt)
    row["fields"]["dt"] = "1"
    assert sample_route.resolve(row)[1]["points"] == 10_000_000
    row["fields"].update(duration="10000001", dt="50")
    with pytest.raises(ValueError, match="时长"):
        sample_route.resolve(row)


def test_it_long_run_creation_and_recovery_without_full_preallocation(tmp_path, monkeypatch):
    from types import SimpleNamespace

    from voltlab.workflow.sample_live import SampleStream
    from voltlab.workflow.storage import long_rows

    monkeypatch.setattr(long_rows, "BLOCK_BYTES", 128)
    row = design()
    row["fields"].update(duration="10000000", dt="1")
    stream = SampleStream(
        row,
        SimpleNamespace(origin="sample-transport-replay"),
        "simulated",
        dict(maxCurrentA=0.001),
        settings={},
        folder=tmp_path,
    )
    assert stream.total == 10_000_000 and len(stream.matrix) <= 4096
    stream.recorder = None
    stream.spec = sample_route.channel(stream.native, stream.audit, dict(zero=0.0, gain=1.0))
    divider = stream.spec.divider
    try:
        for n in range(4100):
            word = (32768 + n % 97) * divider
            stream._point(word.to_bytes(stream.width, "little"), 0.01 * n)
            if n in (4094, 4098):
                stream._save()
                if n == 4094:
                    old = stream.items[0][1][1]
    finally:
        stream.growth.close()
        if stream.recorder is not None:
            stream.recorder.close()
    items, settings, state = sessions.load(stream.path, raw_sample_channels=True)
    assert state == "incomplete" and settings["conditionsFrom"] == row
    name, (_, x, y, _) = items[0]
    assert np.array_equal(x, np.arange(1, 4100))
    assert np.array_equal(old, x[:4095])
    assert np.array_equal(y, stream.matrix[:4099, 1])
    assert np.array_equal(name.source["原码字节 1–5 / LE"], (32768 + np.arange(4099) % 97) * divider)


def test_display_scales_keep_spikes_without_changing_sampling():
    from voltlab.reporting.live_current import snapshot

    row = design()
    row["fields"].update(duration="86400", dt="1")
    base = sample_route.resolve(row)[0]
    row["fields"]["scales"] = "2"
    native, program, _ = sample_route.resolve(row)
    assert native.request == base.request and native.setup == base.setup
    x = np.arange(1, 86401)
    y = np.zeros_like(x, dtype=float)
    y[45001:45003] = [0.002, -0.004]
    s = snapshot(program, ("", ("t", x, y, None)), 0)
    assert s["limits"] == [0, 86400] and len(s["x"]) <= 960
    assert s["last"] == [86400, 0]
    assert s["y"][s["x"].index(45002)] == 0.002
    assert s["y"][s["x"].index(45003)] == -0.004
