"""AC sample acquisition from the desktop queue, including the calibrated waveform."""

from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_sine_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.experiments import sample_route
from voltlab.workflow import sequence_receipt, sessions, worklist


def review(api, sample, row):
    calls, rows = sample
    rows[:] = [row, rows[0]]
    g = ok(api, "deviceQueueReview", dict(title="AC sample", samples=rows))
    assert not calls and g["steps"][0]["scope"] == "sample"
    return g, confirmed(api, g)


@pytest.mark.parametrize(
    "method,fields",
    [
        ("acv", dict(qt=".08")),
        ("shacv", dict(amp="74", ei=".3156", ef=".2616", freq="410", period=".112")),
        ("shacv", dict(freq="10", period=".25", amp="7.42", si="9")),
    ],
)
def test_ac_queue(api, sample, method, fields):
    row = experiment(method, **fields)
    g, p = review(api, sample, row)
    _, out = finished(api, p, next_(api, p), timeout=10)
    assert out["state"] == "running" and not out["error"] and out["done"] == 1, (out, api._session.error)
    (wire,) = sample[0]
    assert wire.connected and wire.at == len(wire.events)
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, opts, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "complete" and opts["conditionsFrom"] == row
    assert [n.metadata["通道"] for n, _ in items] == ["幅值", "同相", "正交"]
    a, i, q = (it[1][2] for it in items)
    assert np.allclose(a, np.hypot(i, q), atol=0, rtol=2e-7)
    for name, (kind, x, y, _) in items:
        assert kind == "E" and len(x) == len(wire.words)
        assert np.array_equal(name.source["方案折算电位 / V vs. RHE"], x + 0.3)
        assert np.array_equal(name.source["方案折算电流密度 / (mA/cm²)"], y * 4000)
        assert name.source["原码字节 21–22 / LE"][0] == 32856
        assert name.source["采样分量 6 电流 / A"][0] < 0
        assert name.metadata["每点字节数"] == 24
        t = name.metadata["样品采集核查"]
        assert t["wave"]["previous"] == t["wave"]["verified"] and len(t["wave"]["replies"]) == 2
        assert t["series"]["acknowledged"] == len(wire.words)
        assert t["series"]["conversions"] == len(wire.words) * 6
        assert t["exit_sequence"] == "sent" and t["closed"]
        assert [s["slot"] for s in t["steps"] if s["slot"] in (67, 2, 24, 23)] == [67, 23, 23, 67, 2, 24]


@pytest.mark.parametrize(
    "sample,count,prefix", [("prefix", 4, 13), ("stop", 4, 0), ("last", 12, 0)], indirect=["sample"]
)
def test_stop_incomplete_or_unacknowledged(api, sample, count, prefix):
    row = experiment("acv", period=".2")
    g, p = review(api, sample, row)
    started = next_(api, p)
    limit = monotonic() + 6
    while not sample[0] and monotonic() < limit:
        sleep(0.004)
    (wire,) = sample[0]
    assert wire.pause.wait(6)
    api._session.request_stop()
    _, out = finished(api, p, started, stop=True)
    assert not out["error"] and out["done"] == 0 and out["state"] == "stopped", out
    g = worklist.load(g["key"])
    first, second = g["steps"]
    assert second["state"] == "pending" and wire.at == len(wire.events)
    items, _, state = sequence_receipt.inspect(g, first, worklist.record_path(first))
    assert state == "stopped" and {len(d[1]) for n, d in items} == {count}
    t = items[0][0].metadata["样品采集核查"]
    assert t["series"]["acknowledged"] == min(count, 11)
    assert t["stop"].get("partial_bytes", 0) == prefix
    assert t["closed"] and t["exit_sequence"] == "sent"


@pytest.mark.parametrize(
    "sample,connected,points",
    [
        ("id", False, 0),
        ("profile", True, 0),
        ("calibration", False, 0),
        ("current", True, 4),
        ("aux", True, 4),
        ("bad-word", True, 4),
        ("broken-ack", True, 5),
    ],
    indirect=["sample"],
)
def test_block_bad_table_component_or_ack(api, sample, connected, points, request):
    g, p = review(api, sample, experiment("acv"))
    _, out = finished(api, p, next_(api, p))
    run = api._session
    (wire,) = sample[0]
    assert out["done"] == 0 and out["error"] and not api.call("deviceQueueAdvance", p)["ok"]
    assert run.count == points and wire.connected == connected, (out, run.count, wire.connected)
    assert run.trace["closed"] and worklist.load(g["key"])["steps"][1]["state"] == "pending"
    fault = request.node.callspec.params["sample"]
    if points:
        if fault == "current":
            # Only one phase was delivered when the current limit tripped.
            # The already queued suffix stays in the drain, not the curve.
            assert run.trace["exit_sequence"] == "pending"
            assert run.trace["stop"]["excess_bytes"] == 19
            assert run.trace["series"]["rejected"]["component"] == 1
        else:
            assert run.trace["exit_sequence"] == "sent", out
        assert run.trace["series"]["acknowledged"] == 4
        if points == 4:
            assert run.trace["series"]["rejected"]["index"] == 5
        items, _, state = sessions.load(run.path, raw_sample_channels=True)
        assert state == "incomplete" and len(items) == 3
        assert all(len(data[1]) == points for nm, data in items)
    else:
        assert not getattr(wire, "started", False)
        assert {"profile": "仪器配置变化", "id": "编号回读不符", "calibration": "输出校准无效"}[
            fault
        ] in run.error, run.error
        if fault != "calibration":
            assert run.trace["exit_sequence"] == "sent"


@pytest.mark.parametrize("attribute", ["digest", "ack", "table", "aux"])
def test_corrupt_receipt(api, sample, monkeypatch, attribute):
    from voltlab.workflow import sample_receipt

    original = sample_receipt.inspect

    def inspect(g, s, items, settings, state, summary):
        t = items[0][0].metadata["样品采集核查"]
        if attribute == "digest":
            t["wave"]["sha256"] = "0" * 64
        if attribute == "ack":
            t["series"]["acknowledged"] -= 1
        if attribute == "table":
            next(k for k in t["steps"] if k["slot"] == 23)["table_bytes"] += 2
        if attribute == "aux":
            name = items[1][0]
            name.source["采样分量 6 电流 / A"] = np.zeros(len(items[1][1][1]))
        for nm, _ in items:
            nm.metadata["样品采集核查"] = t
        return original(g, s, items, settings, state, summary)

    monkeypatch.setattr(sample_receipt, "inspect", inspect)
    _, p = review(api, sample, experiment("shacv", si="13.5"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and out["done"] == 0 and not api.call("deviceQueueAdvance", p)["ok"]


def test_sweep_parameters_independent_of_envelope():
    from voltlab.acquisition.checks.sine import waveform
    from voltlab.experiments.native_program import compile_requests

    for m, hi in (("acv", "10000"), ("shacv", "5000")):
        for code in range(1, 13):
            for f, dt in ((".1", "11"), ("1", "2"), (hi, ".13")):
                _, p, a = sample_route.resolve(
                    experiment(
                        m, ei="-1", ef="1.61", freq=f, period=dt, sens="1e-" + str(code), amp="105"
                    )
                )
                assert (
                    p["channels"] == 3
                    and p["points"] == 580
                    and p["lowV"] <= -1.405
                    and p["highV"] >= 1.415
                )
                assert compile_requests(a)["encoding"] == "calibration"
                actual = compile_requests(a, coeff={"ratio": 1.0, "waveFactor": 1.0})
                assert actual["bodySha256"] == p["requestSha256"] and actual["primarySlots"] == [24]
    with pytest.raises(ValueError, match="跨度"):
        sample_route.resolve(experiment("shacv", ei=".300", ef=".309", si="1"))
    sample_route.resolve(experiment("acv", ei=".300", ef=".3101", si="1"))
    # Fractional amplitudes with the same native ID produce different tables.
    p, q = (sample_route.resolve(experiment("acv", amp=amp))[0] for amp in ("8.89", "8.901"))
    assert (
        p.identifier == q.identifier
        and p.band != q.band
        and waveform(p, 1.0).digest != waveform(q, 1.0).digest
    )
    for kw in (dict(auto="on"), dict(bias="on"), dict(amp="44.5"), dict(freq="10", period=".15")):
        with pytest.raises(ValueError):
            sample_route.resolve(experiment("acv", **kw))
