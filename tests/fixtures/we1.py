"""Deterministic byte source for WE1 imports and hidden desktop replay. No serial port."""

import json
import struct
from collections import deque
from types import SimpleNamespace

from voltlab.acquisition import we1_check as w
from voltlab.acquisition.calibration import converter_fields
from voltlab.acquisition.we1_record import verify

COEFF = dict(channel=1, span=10.0, zero=0.0, gain=1.0, hold_gain=1.02564)


def word(spec, value=0.0):
    scale = getattr(spec, "amplification", 1)
    if spec.method in w.SCANS and spec.mode == 14:
        return (bytes([3]) + round(32768 + value * 32768 / 0.01).to_bytes(2, "little")) * spec.reads
    if spec.method in w.ADC_METHODS:
        v = value / spec.sensitivity
    else:
        v = value / 1e-4 if spec.method in ("BE", "HMV") else -value * scale
    n = int((32768 + v * 32768 / spec.full_scale) * spec.divider)
    raw = n.to_bytes(max(2, spec.mode), "little")
    if spec.method == "BE" and spec.fixed_code is None:
        return b"\x04" + raw
    if spec.method == "HMV":
        return raw * 2 + b"\0"
    return b"\0" + raw if spec.method in ("CP", "PSA") else raw


def simulate(monkeypatch):
    now = 0.0

    def clock():
        nonlocal now
        now += 0.001
        return now

    monkeypatch.setattr(w, "perf_counter", clock)
    monkeypatch.setattr(w, "sleep", lambda n: None)
    stops = []

    def stop(link, *, abort):
        stops.append(abort)
        link.trace["stop"] = {"excess_bytes": len(link.port.data)}
        link.port.data.clear()

    monkeypatch.setattr(w.ocpt_run, "_stop", stop)

    def make(payload, short=False):
        class Port:
            data = deque(payload)
            timeout = None

            def read(self, n):
                return bytes(
                    self.data.popleft() for _ in range(min(n, 1 if short else n, len(self.data)))
                )

        requests = []

        def request(packet, **kwargs):
            requests.append((packet, kwargs))
            if packet == w.hmv_resistor.UPLOAD:
                assert kwargs["table"] == b"\x00\x80" * 200
                return b"\x80"
            if packet == w.CHECK:
                return (32768 * 50000).to_bytes(4, "little")
            if int.from_bytes(packet[:2], "little") == 7:
                return (32768 * 9999).to_bytes(4, "little")
            return b""

        return SimpleNamespace(port=Port(), trace={}, aligned=True, request=request), requests

    return make, stops


def synthetic(simulated, method="CP", reverse=False):
    make, _ = simulated
    plan = w.program(method, reverse=reverse)
    values = [0.0] * 4 + [9.0, -2.4, -9.0, 2.4] + [0.0] * 10
    raw = struct.pack(
        "<18I", *[round(32768 * 50000 * (1 + x / s)) for x, s in zip(values, (10, 2.5) * 9)]
    )
    cal = converter_fields(raw[:4], raw)
    coeff = dict(cal["rows"][0], hold_gain=w.dac.scale(1.0))
    spec = plan.channel(coeff)
    if method == "CP":
        payload = b"".join(bytes([tag]) + word(spec)[1:] for tag in w.cp_tags(plan)) + b"\x63"
    elif method == "PSA":
        payload = word(spec) * 8 + b"\x63"
    else:
        payload = word(spec) * spec.length
    link, sent = make(payload, short=True)
    w.execute(link, plan, coeff, rde_disconnected=method == "HMV")
    trace = link.trace
    trace.update(
        method=method,
        reverse=reverse,
        ratio=1.0,
        calibration=cal,
        opened=True,
        closed=True,
        schema=w.TRACE_SCHEMA,
        driver_revision=w.DRIVER_REVISION,
        configuration=dict(method=method, reverse=reverse, cp_segments=2),
        firmware=dict(version="22.02", revision="2022-10-11"),
        steps=[
            dict(slot=s, complete=True)
            for s in [112, 112, 112, 63] + [int.from_bytes(p[:2], "little") for p, _ in sent]
        ],
        stop=dict(sent=2 if method in ("i-t", "CPCR", "BE") else 0, excess_bytes=0, trailing_bytes=0),
    )
    if method == "PSA":
        requests = (s for s in trace["steps"] if s["slot"] == 7)
        for step, row in zip(requests, trace["series"]["monitor"], strict=True):
            step.update(
                bytes=4,
                echo=[dict(tx=token, rx=token, ms=1.0) for token in ("55", "AA")],
                reply_hex=row["raw_hex"],
            )
    return json.loads(json.dumps(trace))


def saved_driver(evidence, *, waiting=None, proceed=None, failure=None, empty=False, target="COM3"):
    """Emit the same events as the serial driver without a COM port."""

    def run(port, *, trace, on_ready, on_point, on_monitor, **p):
        assert port == target and p["we1_connected"] is True
        assert p["rde_disconnected"] is (evidence["method"] == "HMV")
        assert p["method"] == evidence["method"] and p["reverse"] is evidence["reverse"]
        series = evidence["series"]
        trace.update(opened=True, closed=False)
        if not on_ready(
            evidence["firmware"], evidence["ratio"], evidence["calibration"], verify(evidence).spec
        ):
            trace.update(closed=True, series=dict(state="cancelled"))
            raise InterruptedError
        trace["exit_sequence"] = "pending"
        try:
            if not empty:
                for row in series["monitor"]:
                    on_monitor(row)
            if waiting:
                if not empty and not series["monitor"]:
                    for row in series["readings"][:3]:
                        on_point(row)
                waiting.set()
                while not proceed.wait(0.01):
                    if p["cancel"]():
                        trace.update(closed=True, exit_sequence="sent", series=dict(state="interrupted"))
                        raise InterruptedError
            for row in series["readings"][3 if waiting and not series["monitor"] else 0 :]:
                on_point(dict(row, value=1.0) if failure == "raw" else row)
            if failure == "final":
                trace.update(evidence, closed=False)
            else:
                trace.update(evidence)
        except (ValueError, OSError):
            if not trace.get("closed") and failure == "raw":
                trace.update(closed=True, exit_sequence="sent", series=dict(state="interrupted"))
            raise

    return run
