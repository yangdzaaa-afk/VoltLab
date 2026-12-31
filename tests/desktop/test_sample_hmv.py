"""HMV through local sample entry, including common-mode and status trips."""

from dataclasses import replace
from time import monotonic, sleep

import numpy as np
import pytest

from tests.desktop.sample_hmv_peer import experiment
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import finished, next_
from tests.desktop.test_sample_sequence import sample as sample
from tests.desktop.test_sample_sine import review
from voltlab.acquisition.checks.hmv_scan import encode
from voltlab.acquisition.sample_route import LocalBinding
from voltlab.experiments import sample_route
from voltlab.workflow import sample_bytes, sequence_receipt, worklist
from voltlab.workflow.live_readout import LiveReadout


def allowed(api):
    old = api._capture.sample_binding
    api._capture.sample_binding = LocalBinding(replace(old.profile, rde_disconnected=True))


def test_encoder_refuses_fractional_periods():
    with pytest.raises(ValueError, match="周期数"):
        encode(experiment(cycles="2.75")["fields"], 4, 1.0)


def test_ports_and_motor(api, sample):
    def check(row):
        return api.call("instrumentPlanReview", dict(scope="sample", row=row))

    assert "RDE" in check(experiment())["error"]
    allowed(api)
    assert "非零转速" in check(experiment(rpm="400", modulation="100"))["error"]
    assert not check(experiment(ef="1.25"))["ok"]
    assert not sample[0]


@pytest.mark.parametrize(
    "fields", [{}, dict(ei=".24", ef=".39", si="7.5", modfreq="4", cycles="2", qt="0")]
)
def test_dual_windows(api, sample, fields):
    row = experiment(**fields)
    allowed(api)
    g, p = review(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert out["done"] == 1 and out["state"] == "running", (
        out,
        api._session.error,
        api._session.trace.get("series", {}).get("failure"),
    )
    (wire,) = sample[0]
    assert wire.at == len(wire.events) and bool(wire.monitored) == bool(float(row["fields"]["qt"]))
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, opts, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "complete" and opts["conditionsFrom"] == row
    name, (kind, x, y, _) = items[0]
    assert kind == "E"
    native, _, _ = sample_route.resolve(row)
    assert np.array_equal(x, [native.wave.coordinate(j + 1) for j in range(len(y))])
    assert np.array_equal(name.source["方案折算电位 / V vs. RHE"], x + 0.3)
    assert np.array_equal(name.source["方案折算电流密度 / (mA/cm²)"], y * 4000)
    assert np.allclose(
        (name.source["采样分量 1 电流 / A"] - name.source["采样分量 2 电流 / A"]) / 2,
        y,
        atol=2e-11,
        rtol=1e-6,
    )
    assert not np.any(name.source["状态字节"])
    assert sample_bytes._words(name, len(y), 11).tobytes() == b"".join(wire.words)
    t = name.metadata["样品采集核查"]
    assert t["rotation"]["reply"] == "57" and t["series"]["conversions"] == 2 * len(x)
    assert t["closed"] and t["exit_sequence"] == "sent" and t["stop"]["sent"] == 0
    assert [s["slot"] for s in t["steps"] if s["slot"] in (50, 51, 2, 84)] == [50, 2, 51, 84]
    assert LiveReadout(None).values(items, dict(method="HMV"))["current"]["difference"]


@pytest.mark.parametrize("sample", ["overcurrent", "status", "half", "ack", "reset"], indirect=True)
def test_no_advance_after_fault(api, sample):
    allowed(api)
    g, p = review(api, sample, experiment(qt="0"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1, out
    assert worklist.load(g["key"])["steps"][1]["state"] == "pending"
    (wire,) = sample[0]
    t = api._session.trace
    if "rotation" in t and t["rotation"]["reply"] == "58":
        assert not wire.started and wire.at == len(wire.events) and t["exit_sequence"] == "sent"
    elif wire.events[-4][0] == b"reset rejected":
        assert t["exit_sequence"] != "sent"
    else:
        assert wire.at == len(wire.events) and wire.started and api._session.count == 4
        assert t["series"]["rejected"]["index"] == 5 and t["stop"]["sent"] == 2


@pytest.mark.parametrize("sample", ["stop"], indirect=True)
def test_cancel(api, sample):
    allowed(api)
    g, p = review(api, sample, experiment(qt="0"))
    start = next_(api, p)
    deadline = monotonic() + 5
    while not sample[0] and monotonic() < deadline:
        sleep(0.01)
    (wire,) = sample[0]
    assert wire.ready.wait(5)
    api._session.request_stop()
    _, out = finished(api, p, start, stop=True)
    assert out["state"] == "stopped" and not out["error"] and wire.at == len(wire.events)
    g = worklist.load(g["key"])
    step = g["steps"][0]
    items, _, state = sequence_receipt.inspect(g, step, worklist.record_path(step))
    assert state == "stopped" and len(items[0][1][1]) == 4
    assert items[0][0].metadata["样品采集核查"]["stop"]["sent"] == 2
