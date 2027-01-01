"""Synthetic wide step settings and device-dependent voltage reconstruction."""

from hashlib import sha256

import numpy as np
import pytest

from tests.desktop import sample_steps_peer
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import finished, next_
from tests.desktop.test_sample_sequence import sample as sample
from tests.desktop.test_sample_steps import prepare
from voltlab.acquisition import chi660
from voltlab.acquisition import sample_route as bindings
from voltlab.experiments import native_program, sample_route, sample_steps
from voltlab.workflow import sessions, worklist


def configure(api, monkeypatch):
    api._capture.sample_binding = bindings.LocalBinding(
        bindings.LocalProfile("COM3", "synthetic", "test only", 0.001, -10, 10, 0.05, "sim-only")
    )
    ratio_bytes = round(1.00321 * (1 << 31)).to_bytes(4, "little")
    peer = sample_steps_peer.transcript
    monkeypatch.setattr(sample_steps_peer, "transcript", lambda r, f: peer(r, f, ratio_bytes=ratio_bytes))
    return chi660.ratio_value(ratio_bytes)


def plan(method):
    f = dict(qt="0.06")
    if method == "step":
        f.update(ei="4.45", steps="8.25:0.3,-2.7:0.6,4.2:0.15")
    elif method == "ca":
        f.update(ei="-4.71", eh="-3.7", el="-7.3", pn="p")
    else:
        f.update(ei="-2.81", ef="7.7")
    return sample_steps_peer.experiment(method, **f)


@pytest.mark.parametrize("method", ["ca", "cc", "step"])
def test_calibrated_step_program(api, sample, monkeypatch, method):
    ratio = configure(api, monkeypatch)
    row = plan(method)
    nominal, program, audit = sample_route.resolve(row)
    assert program["requiresDeviceRatio"]
    assert native_program.compile_requests(audit)["encoding"] == "calibration-required"
    actual = native_program.adc(audit["operationalPlan"], ratio=ratio)
    reviewed = native_program.compile_requests(audit, coeff=dict(ratio=ratio))
    assert reviewed["bodySha256"] == sha256(actual.request).hexdigest()
    assert nominal.request != actual.request
    calls, _ = sample
    group, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert not out["error"] and out["done"] == 1, out
    assert len(calls) == 1 and calls[0].at == len(calls[0].events)
    step = worklist.load(group["key"])["steps"][0]
    items, opts, state = sessions.load(worklist.record_path(step))
    assert state == "complete" and opts["conditionsFrom"] == row
    nm = items[0][0]
    trace = nm.metadata["样品采集核查"]
    assert trace["ratio"] == ratio
    assert trace["series"]["request_hex"] == actual.request.hex()
    assert trace["digital_setpoint_V"] == sample_steps.start(actual, ratio)
    assert trace["quiet_setpoint_V"] == reviewed["connectedV"]
    assert trace["step_levels"]["levelsV"] == reviewed["levelsV"] != program["levelsV"]
    assert nm.metadata["各段数字设定电位 / V"] == reviewed["levelsV"]
    assert np.array_equal(nm.source["设定电位 / V"], [s[2] for s in sample_steps.positions(reviewed)])
    assert np.array_equal(nm.source["方案折算电位 / V vs. RHE"], nm.source["设定电位 / V"] + 0.3)
    assert np.allclose(reviewed["levelsV"], program["requestedLevelsV"], atol=0.00021, rtol=0)


def test_guard_rechecks_start_after_reading_device_ratio(api, sample, monkeypatch):
    ratio = configure(api, monkeypatch)
    api._capture.sample_binding = bindings.LocalBinding(
        bindings.LocalProfile("COM3", "synthetic", "test only", 0.001, -3.1102, 9.0, 0.05, "sim-only")
    )
    row = plan("cc")
    row["fields"]["ef"] = "7.77"
    _, program, audit = sample_route.resolve(row)
    actual = native_program.adc(audit["operationalPlan"], ratio=ratio)
    assert sample_steps.start(actual, ratio) < -3.1102 < program["previewSetpointV"]
    calls, _ = sample
    _, p = prepare(api, sample, row)
    _, out = finished(api, p, next_(api, p))
    assert "保护窗口" in out["error"], out
    assert len(calls) == 1 and calls[0].at < 33 and not calls[0].started
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("damage", ["calibration", "level"])
def test_cannot_advance_after_step_evidence_damage(api, sample, monkeypatch, damage):
    from voltlab.workflow import sample_receipt

    configure(api, monkeypatch)
    check = sample_receipt.inspect

    def corrupt(group, step, items, settings, state, summary):
        nm = items[0][0]
        trace = nm.metadata["样品采集核查"]
        if damage == "calibration":
            trace["ratio"] = 1.0
        else:
            trace["step_levels"]["levelsV"][1] += 0.001
        return check(group, step, items, settings, state, summary)

    monkeypatch.setattr(sample_receipt, "inspect", corrupt)
    _, p = prepare(api, sample, plan("step"))
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("tech", ["ca", "cc", "step"])
def test_step_combination_must_fit_a_common_dac_range(tech):
    row = plan(tech)
    f = row["fields"]
    if tech == "cc":
        f.update(ei="-6.8", ef="7.0")
    elif tech == "ca":
        f.update(eh="7.0", el="-6.8")
    else:
        f.update(steps="7.0:0.3,-6.8:0.6")
    with pytest.raises(ValueError, match="跨度"):
        sample_route.resolve(row)
