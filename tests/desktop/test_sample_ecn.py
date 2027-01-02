"""Ordinary ECN startup, simultaneous channels and failure containment. Simulated USB."""

from dataclasses import replace
from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_ecn_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_route import design
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.acquisition.sample_route import LocalBinding
from voltlab.data import noise
from voltlab.experiments import sample_route
from voltlab.workflow import sample_bytes, sequence_receipt, sessions, worklist


def configure(api, mode):
    capture = api._capture
    capture.sample_binding = LocalBinding(
        replace(capture.sample_binding.profile, noise_wiring=mode, max_current=0.00002)
    )


def review(api, sample, row):
    calls, rows = sample
    rows[:] = [row, experiment(signal="i", gain="1")]
    configure(api, "reference")
    g = ok(api, "deviceQueueReview", dict(title="pair", samples=rows))
    assert not calls and g["steps"][0]["scope"] == "sample"
    return g, confirmed(api, g)


@pytest.mark.parametrize(
    "fields",
    [
        {},
        dict(signal="i", gain="1", dt=".153", qt="0", sens="1e-3"),
        dict(signal="e", gain="1000", dt="1", sens="1e-9"),
        dict(dt=".01", duration="10"),
        dict(dt=".0999", duration="10", signal="i", gain="1"),
    ],
)
def test_noise_capture(api, sample, fields):
    row = experiment(**fields)
    g, p = review(api, sample, row)
    started = next_(api, p)
    _, out = finished(api, p, started)
    run = api._session
    assert out["done"] == 1 and out["state"] == "running", (
        out,
        run.error,
        run.trace.get("steps", [{}])[-1],
    )
    group = worklist.load(g["key"])
    st = group["steps"][0]
    items, _, state = sequence_receipt.inspect(group, st, worklist.record_path(st))
    (wire,) = sample[0]
    assert state == "complete" and wire.at == len(wire.events)
    raw = b"".join(wire.words)
    pr = run.program
    assert len(items) == pr["channels"] and len(items[0][1][1]) == pr["points"]
    for n, (k, x, y, _) in items:
        np.testing.assert_array_equal(x, np.arange(1, len(x) + 1) * float(row["fields"]["dt"]))
        assert sample_bytes._words(n, len(x), 5 * len(items)).tobytes() == raw
        assert not any("RHE" in key for key in n.source)
        assert n.metadata["样品采集核查"]["series"]["state"] == "complete"
        assert noise.statistics([(n, (k, x, y, None))])["paired"] == (len(items) == 2)
        assert np.max(abs(y)) < 0.01
    if len(items) == 2:
        assert [i[1][0] for i in items] == ["t", "U"]
        np.testing.assert_array_equal(items[0][0].source[noise.VOLTAGE], items[1][1][2])


def test_standalone_plan_status_does_not_require_an_open_workstation():
    from voltlab.desktop.controllers.planned_capture import acquisition_targets

    assert acquisition_targets(None, None, {"method": "ecn"}) == ["detached-input-only"]
    assert "internal-resistor-only" in acquisition_targets(None, None, {"method": "cv"})


def test_noise_wiring_is_exclusive(api, sample):
    def can(row):
        return api.call("instrumentPlanReview", dict(row=row, scope="sample"))["ok"]

    assert not can(experiment())
    configure(api, "current")
    assert not can(experiment()) and not can(experiment(signal="e"))
    assert can(experiment(signal="i", gain="1"))
    assert not can(design())
    configure(api, "reference")
    assert can(experiment()) and not can(design())
    assert ok(api, "instrumentPlanTargets", {"method": "ecn"}) == ["sample"]
    assert not ok(api, "instrumentPlanTargets", {"method": "cv"})
    assert not api.call("instrumentPlanReview", dict(row=design(), scope="internal-resistor-only"))["ok"]
    assert not can(experiment(signal="i", gain="100"))
    assert not can(experiment(sens=".000015"))
    assert not sample[0]


@pytest.mark.parametrize(
    "sample",
    ["stop", "split", "bad", "overflow", "trip", "early", "tail", "zero", "reference", "exit"],
    indirect=True,
)
def test_faults_never_run_a_second_experiment(api, sample, request):
    fault = request.node.callspec.params["sample"]
    calls, _ = sample
    g, p = review(api, sample, experiment())
    started = next_(api, p)
    run = api._session
    cancelled = fault in ("stop", "split")
    if cancelled:
        until = monotonic() + 4
        while not calls and monotonic() < until:
            sleep(0.01)
        assert calls and calls[0].ready.wait(4)
        run.request_stop()
    _, out = finished(api, p, started)
    (wire,) = calls
    assert out["state"] != "running" and not api.call("deviceQueueAdvance", p)["ok"]
    g = worklist.load(g["key"])
    assert g["steps"][1]["state"] == "pending"
    t = run.trace
    s = t["series"]
    assert t["closed"]
    if fault in ("zero", "reference"):
        assert not wire.started and t["exit_sequence"] == "sent" and run.count == 0
        assert ("零点" if fault == "zero" else "参比") in run.error
        return
    assert wire.started and t["stop"]["sent"] == 2
    items, _, state = sessions.load(run.path, raw_sample_channels=True)
    assert state == ("stopped" if cancelled else "incomplete"), (out, run.error)
    assert all(len(x) == run.count for n, (_, x, y, _) in items)
    if cancelled:
        assert t["exit_sequence"] == "sent" and not run.error
        sequence_receipt.inspect(g, g["steps"][0], run.path)
    if fault in ("early", "split"):
        assert s["partial_hex"] == wire.words[5].hex() and run.count == 5
    if fault == "split":
        for name, _ in items:
            assert "5 字节" in name.metadata["停止阶段"]
            assert name.metadata["样品采集核查"]["series"]["partial_hex"] == wire.words[5].hex()
    if fault in ("bad", "overflow", "trip"):
        assert run.count == 5 and s["rejected"]["raw_hex"] == wire.words[5].hex()
    if fault in ("exit", "tail"):
        assert t["exit_sequence"] == "pending" and run.count == run.total


def test_corrupt_aligned_trace_and_baseline_reject_handoff(api, sample):
    from copy import deepcopy

    from voltlab.workflow import sample_receipt

    g, p = review(api, sample, experiment())
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1
    g = worklist.load(g["key"])
    step = g["steps"][0]
    path = worklist.record_path(step)
    items, settings, state = sequence_receipt.inspect(g, step, path)
    summary = sessions.describe(path)
    for channel, key in (
        (0, "原码字节 6–10 / LE"),
        (1, noise.CURRENT),
        (0, "原厂累计时间 / s"),
        (1, "ADC 2 校正电压 / V"),
    ):
        altered = deepcopy(items)
        altered[channel][0].source[key][0] += 1
        with pytest.raises(ValueError):
            sample_receipt.inspect(g, step, altered, settings, state, summary)
    for nm, _ in items:
        nm.metadata["样品采集核查"]["series"]["baseline"] += 0.01
    with pytest.raises(ValueError):
        sample_receipt.inspect(g, step, items, settings, state, summary)


@pytest.mark.parametrize(
    "dt,seconds,n,divider",
    [
        (".1", "100000", 1_000_000, 24750),
        (".02", "100000", 5_000_000, 4750),
        (".01", "100000", 10_000_000, 2250),
        (".5", "86400", 172800, 124750),
        (".137", "11.645", 85, 34000),
    ],
)
def test_sample_clock_and_plan_size(dt, seconds, n, divider):
    native, program, audit = sample_route.resolve(experiment(dt=dt, duration=seconds))
    assert program["points"] == audit["nominalPoints"] == native.count == n
    assert native.divider == divider and program["finalSeconds"] == pytest.approx(float(seconds))
    assert program["inputOnly"] and not program["hardwareVerified"]
    assert not any(key in program for key in ("initialV", "finalV"))


@pytest.mark.parametrize(
    "fields",
    [
        dict(duration="100001"),
        dict(dt=".00999"),
        dict(dt="10.01"),
        dict(qt="-1"),
        dict(sens="1e-10"),
        dict(dt="10", duration="10"),
        dict(gain="10000"),
    ],
)
def test_invalid_sampling_or_missing_second_point(fields):
    with pytest.raises(ValueError):
        sample_route.resolve(experiment(**fields))


def test_ecn_unabridged_clock_and_decoder_limit():
    from voltlab.experiments.sample_ecn import compile_fields

    row = experiment(dt=".01", duration="100000")
    p = compile_fields(row["fields"])
    assert p.count == 10_000_000 and p.divider == 2250
    native, _, _ = sample_route.resolve(row)
    spec = native.spec([dict(channel=j, span=10, zero=0.0, gain=1.0) for j in (1, 2)])
    assert spec.length == p.count and spec.size == 10
    with pytest.raises(ValueError, match="预期点数"):
        replace(spec, length=p.count + 1)
