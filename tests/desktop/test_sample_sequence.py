"""Exercise local sample sequences through the desktop bridge, never a physical port."""

from contextlib import contextmanager

import pytest

from tests.desktop.test_device_sequence import (
    I,
    confirmed,
    finished,
    gate,
    internal_plan,
    next_,
    ok,
    review,
)
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_sample_route import Replay, design
from tests.desktop.test_sample_scan import peer, scan
from voltlab.acquisition import chi660
from voltlab.acquisition import sample_route as bindings
from voltlab.acquisition.link660 import _firmware, exchange
from voltlab.workflow import sessions, worklist

S = "sample"


@pytest.fixture
def sample(api, monkeypatch, request):
    calls = []
    rows = [design(), dict(scan("cv", False), waitBefore="核实电极位置"), scan("lsv", True)]
    api._capture.sample_binding = bindings.LocalBinding(
        bindings.LocalProfile("COM3", "sample", "synthetic", 0.001, -0.5, 0.8, 0.05, "sim-only")
    )

    @contextmanager
    def local(port, *, trace, expected_usb_serial):
        assert (port, expected_usb_serial) == ("COM3", "sim-only")
        row = {k: v for k, v in rows[len(calls)].items() if k != "waitBefore"}
        wire = (Replay if not calls else peer)(row, getattr(request, "param", None)).wire
        calls.append(wire)
        try:
            exchange(wire)
            trace["firmware"] = _firmware(wire)
            yield chi660.Link(wire, trace)
        finally:
            trace["closed"] = True

    monkeypatch.setattr(bindings, "_local_link", local)
    return calls, rows


def test_wait_and_resume_sample(api, sample, monkeypatch):
    from voltlab.desktop.controllers import planned_capture

    def forbidden(*args, **kwargs):
        pytest.fail("Sample sequence depended on the fixture list")

    monkeypatch.setattr(planned_capture, "_fixture_targets", forbidden)
    calls, rows = sample
    g = review(api, [(S, row) for row in rows])
    p = confirmed(api, g)
    first = next_(api, p)
    _, receipt = finished(api, p, first)
    assert receipt["state"] == "running", receipt
    hold = next_(api, p)
    assert hold["waiting"]["instruction"] == "核实电极位置" and len(calls) == 1
    assert not api.call("deviceQueueAdvance", dict(p, waitAck={"index": 1, "token": "bad"}))["ok"]
    assert len(calls) == 1
    second = gate(api, p, hold)
    _, receipt = finished(api, p, second)
    assert receipt["state"] == "running", receipt
    _, receipt = finished(api, p, next_(api, p))
    assert receipt["state"] == "complete", receipt
    reopened = worklist.load(g["key"])
    assert len(calls) == 3 and len({s["file"] for s in reopened["steps"]}) == 3
    for i, s in enumerate(reopened["steps"]):
        assert s["state"] == "complete", s.get("error")
        items, settings, state = sessions.load(worklist.record_path(s))
        assert state == "complete" and len(items[0][1][1]) == [12, 160, 100][i]
        assert settings["deviceSequence"]["step"] == i
        assert settings["conditionsFrom"]["ref"] == rows[i]["ref"]


def test_wait_cancel_and_separate_scope(api, sample):
    calls, rows = sample
    with pytest.raises(AssertionError, match="不能混"):
        review(api, [(S, rows[0]), (I, internal_plan("it"))])
    g = review(api, [(S, row) for row in rows])
    p = confirmed(api, g)
    _, receipt = finished(api, p, next_(api, p))
    assert receipt["state"] == "running", receipt
    assert next_(api, p)["waiting"]
    assert ok(api, "deviceQueueStop", dict(p, record=None))["done"] == 1
    assert not api.call("deviceQueueAdvance", p)["ok"]
    assert len(calls) == 1
    assert [s["state"] for s in worklist.load(g["key"])["steps"]] == ["complete", "pending", "pending"]
    reopened = ok(api, "deviceQueueReview", dict(parent=g["key"]))
    assert not api.call("deviceQueueAdvance", p)["ok"]
    after = confirmed(api, reopened)
    assert after["index"] == 1 and len(calls) == 1
    waiting = next_(api, after)
    assert waiting["waiting"]["instruction"] == "核实电极位置" and len(calls) == 1
    assert ok(api, "deviceQueueStop", dict(after, record=None))["done"] == 1


@pytest.mark.parametrize("sample", ["stop", "overcurrent", "exit"], indirect=True)
def test_abort_never_advances(api, sample, request):
    from time import monotonic, sleep

    calls, rows = sample
    g = ok(api, "deviceQueueReview", dict(title="fault", samples=rows))
    p = confirmed(api, g)
    launched = next_(api, p)
    if request.node.callspec.params["sample"] == "stop":
        deadline = monotonic() + 5
        while not calls and monotonic() < deadline:
            sleep(0.01)
        assert calls and calls[0].ready.wait(5)
        api._session.request_stop()
    _, result = finished(api, p, launched)
    assert result["state"] == "stopped" and result["done"] == 0
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]
    assert all(s["state"] == "pending" for s in worklist.load(g["key"])["steps"][1:])


def test_sample_charge_separate_consent_and_receipt(api, sample):
    calls, rows = sample
    rows[0]["fields"]["charge"] = "0.000003"
    g = ok(api, "deviceQueueReview", dict(title="Q", samples=rows))
    with pytest.raises(AssertionError, match="确认"):
        confirmed(api, g)
    p = ok(
        api,
        "deviceQueueConfirm",
        dict(
            key=g["key"],
            port="COM3",
            firstScope=S,
            confirmed=True,
            recoveryConfirmed=False,
            acceptChargeEndpoint=True,
        ),
    )
    _, result = finished(api, p, next_(api, p))
    assert result["state"] == "running", result
    first = worklist.load(g["key"])["steps"][0]
    path = worklist.record_path(first)
    summary = sessions.describe(path)
    assert summary["integrity"]["plan"] == "variable" and summary["points"] == 4
    assert len(calls) == 1 and next_(api, p)["waiting"]
    assert ok(api, "deviceQueueStop", dict(p, record=None))["done"] == 1


def test_sample_24h_plan_does_not_inherit_the_bench_buffer(api, sample):
    calls, rows = sample
    rows[0]["fields"].update(dt="1", duration="86400")
    g = ok(api, "deviceQueueReview", dict(title="long", samples=rows))
    assert g["steps"][0]["plan"]["program"]["points"] == 86400 and not calls


def test_sample_plan_change_does_not_rebind_to_another_device(api, sample):
    from dataclasses import replace

    calls, rows = sample
    g = ok(api, "deviceQueueReview", dict(title="binding", samples=rows))
    p = confirmed(api, g)
    binding = api._capture.sample_binding
    api._capture.sample_binding = bindings.LocalBinding(replace(binding.profile, usb_serial="changed"))
    assert not api.call("deviceQueueAdvance", p)["ok"] and not calls
    assert worklist.load(g["key"])["state"] == "stopped"


def test_changed_adc_column_cannot_authorize_next_step(api, sample, monkeypatch):
    calls, rows = sample
    g = ok(api, "deviceQueueReview", dict(title="receipt", samples=rows))
    p = confirmed(api, g)
    first = next_(api, p)
    api._session.thread.join(8)
    assert api._session.state == "complete"
    load = sessions.load

    def bad_column(*args, **kwargs):
        items, settings, state = load(*args, **kwargs)
        name = items[0][0]
        key = next(k for k in name.source if k.startswith("原码字节"))
        name.source[key] = name.source[key].copy()
        name.source[key][-1] = 0
        return items, settings, state

    monkeypatch.setattr(sessions, "load", bad_column)
    _, receipt = finished(api, p, first)
    assert receipt["state"] == "stopped" and "原码" in receipt["error"]
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]


def test_cancel_during_bias_does_not_report_a_missing_measurement_or_launch_cv(api, sample):
    from time import monotonic, sleep

    calls, rows = sample
    rows[0]["fields"]["qt"] = "2"
    g = ok(api, "deviceQueueReview", dict(title="hold stop", samples=rows))
    p = confirmed(api, g)
    first = next_(api, p)
    deadline = monotonic() + 6
    while not calls and monotonic() < deadline:
        sleep(0.01)
    assert calls and calls[0].ready.wait(6)
    api._session.request_stop()
    view, receipt = finished(api, p, first, stop=True)
    assert view["capture"]["quietStopped"] is True
    assert receipt["state"] == "stopped" and receipt["done"] == 0 and not receipt["error"], receipt
    steps = worklist.load(g["key"])["steps"]
    assert steps[0]["state"] == "stopped" and not steps[0]["file"]
    assert "静置" in steps[0]["note"] and steps[0]["points"] == 0
    assert len(calls) == 1 and not calls[0].started
    assert all(s["state"] == "pending" for s in steps[1:])
    assert not api.call("deviceQueueAdvance", p)["ok"]


def test_missing_quiet_monitor_receipt_blocks_next_sample(api, sample, monkeypatch):
    calls, rows = sample
    rows[0]["fields"]["qt"] = "0.12"
    g = ok(api, "deviceQueueReview", dict(title="hold checks", samples=rows))
    p = confirmed(api, g)
    first = next_(api, p)
    api._session.thread.join(8)
    assert api._session.state == "complete", api._session.error
    load = sessions.load

    def missing(*args, **kwargs):
        items, settings, state = load(*args, **kwargs)
        phase = items[0][0].metadata["样品采集核查"]["quiet"]
        phase["readings_ms_adc_le"] = phase["readings_ms_adc_le"][:-16]
        return items, settings, state

    monkeypatch.setattr(sessions, "load", missing)
    _, receipt = finished(api, p, first)
    assert receipt["state"] == "stopped" and "静置" in receipt["error"]
    assert len(calls) == 1 and not api.call("deviceQueueAdvance", p)["ok"]
