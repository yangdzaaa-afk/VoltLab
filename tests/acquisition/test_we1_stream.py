"""WE1 pipe protocol checked with byte traces and no hardware or network."""

import io
import json
from dataclasses import asdict
from unittest.mock import Mock

import pytest

from tests.fixtures.we1 import simulate, synthetic
from voltlab.acquisition import bench_stream, we1_check, we1_stream
from voltlab.acquisition.we1_record import LiveEvidence, verify

PORT = "COM3"
CONFIG = we1_check.selection("PSA")


@pytest.fixture
def messages(monkeypatch):
    trace = synthetic(simulate(monkeypatch), "PSA")
    series = trace["series"]
    count = dict(point=len(series["readings"]), monitor=len(series["monitor"]))
    return [
        we1_stream._hello(PORT, CONFIG),
        dict(
            event="ready",
            spec=asdict(verify(trace).spec),
            **{k: trace[k] for k in ("firmware", "ratio", "calibration")},
        ),
        *[dict(event="monitor", row=row) for row in series["monitor"]],
        *[dict(event="point", row=row) for row in series["readings"]],
        dict(event="done", trace=trace, stopped=False, reason="", count=count),
    ]


def receive(rows, trace, *, cancelled=False, reject=False):
    data = b"".join(r if isinstance(r, bytes) else json.dumps(r).encode() + b"\n" for r in rows)
    proc = Mock(stdout=io.BytesIO(data))
    proc.wait.return_value = 0
    proc.stdin.write.return_value = 1
    active = None

    def ready(*args):
        nonlocal active
        active = LiveEvidence(CONFIG, *args)
        if reject:
            raise IOError("local record unavailable")
        return True

    try:
        we1_stream.receive(
            proc,
            PORT,
            CONFIG,
            trace=trace,
            on_ready=ready,
            received=lambda kind, row: active.accept(kind, row),
            cancel=lambda: cancelled,
        )
    finally:
        proc.stdin.close.assert_called_once()
        if reject or cancelled:
            proc.stdin.write.assert_any_call(b"S")
    return active


def test_remote_success_verifies_two_clocks_and_raw_words(messages):
    trace = {}
    evidence = receive(messages, trace)
    record = evidence.verify(trace)
    assert len(record.samples) == 8 and len(record.monitor) > 2 and trace["closed"]


def test_cancel_before_remote_output_does_not_enter_driver(monkeypatch):
    control = bench_stream.Control()
    rows = []
    monkeypatch.setattr(we1_check, "acquire", lambda *a, **p: pytest.fail("opened device"))

    def emit(event, **fields):
        rows.append(dict(event=event, **fields))
        control.consume(b"S")

    assert we1_stream.serve(PORT, CONFIG, control=control, emit=emit) == 0
    trace = {}
    receive(rows, trace, cancelled=True)
    assert trace["operator_stop"] and trace["closed"] and trace["opened"] is False


@pytest.mark.parametrize("issue", ["version", "raw", "count", "extra", "truncated", "disk", "eof"])
def test_remote_failure_preserves_available_exit_evidence(messages, issue):
    if issue == "version":
        messages[0]["version"] = "0"
    if issue == "raw":
        messages[2]["row"]["raw_hex"] = "00"
    if issue == "count":
        messages[-1]["count"]["point"] = 1
    if issue == "extra":
        messages.append(b'{"event":"extra"}\n')
    if issue == "truncated":
        messages[-1] = b'{"event":"done"}'
    if issue == "eof":
        messages.pop()
    trace = {}
    with pytest.raises((IOError, ValueError)):
        receive(messages, trace, reject=issue == "disk")
    if issue in ("raw", "count", "extra", "disk"):
        assert trace["closed"]


def test_duplicate_event_fields_are_rejected():
    with pytest.raises(ValueError):
        we1_stream._event(b'{"event":"ready","event":"done"}\n')
