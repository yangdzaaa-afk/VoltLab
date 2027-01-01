"""Sweep grid, calibrated electrode limits and queue receipts on a simulated port."""

from hashlib import sha256

import pytest

from tests.desktop import test_sample_sequence as sequence
from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, next_, ok
from tests.desktop.test_sample_scan import peer, scan
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.acquisition import chi660
from voltlab.acquisition import sample_route as bindings
from voltlab.acquisition.checks import step_levels
from voltlab.acquisition.decoders.adc import sweep
from voltlab.experiments import native_program, sample_route
from voltlab.workflow import sample_receipt, sessions, worklist


def design(tech):
    row = scan(tech)
    f = row["fields"]
    f.update(qt=".05", si="10", v="32.5")
    if tech == "cv":
        f.update(ei="7.87", eh="8.07", el="-1.83", cl="2", endE="7.77")
    else:
        f.update(ei="3.75", ef="4.55")
    return row


def prepare(api, sample, monkeypatch, row, lower=-10):
    api._capture.sample_binding = bindings.LocalBinding(
        bindings.LocalProfile("COM3", "synthetic", "test only", 0.001, lower, 10, 0.05, "sim-only")
    )
    reply = round(1.00321 * (1 << 31)).to_bytes(4, "little")
    monkeypatch.setattr(sequence, "peer", lambda r, f: peer(r, f, ratio_bytes=reply))
    calls, rows = sample
    if lower > 0:
        rows[0]["fields"]["ei"] = "4.4"
    rows[:] = [row, rows[0]]
    group = ok(api, "deviceQueueReview", dict(title="Range selection", samples=rows))
    assert not calls
    return group, confirmed(api, group), chi660.ratio_value(reply)


@pytest.mark.parametrize("tech", ["cv", "lsv"])
def test_sweep_voltage_applied_and_reloaded(api, sample, monkeypatch, tech):
    row = design(tech)
    group, p, ratio = prepare(api, sample, monkeypatch, row)
    base, program, audit = sample_route.resolve(row)
    assert program["requiresDeviceRatio"] and program["scanResolutionMV"] == (
        0.2 if tech == "cv" else 0.1
    )
    assert native_program.compile_requests(audit)["encoding"] == "calibration-required"
    native = native_program.adc(audit["operationalPlan"], ratio=ratio)
    reviewed = native_program.compile_requests(audit, coeff=dict(ratio=ratio))
    assert base.request != native.request and reviewed["bodySha256"] == sha256(native.request).hexdigest()
    _, out = finished(api, p, next_(api, p))
    assert not out["error"] and out["done"] == 1, out
    (wire,) = sample[0]
    assert wire.at == len(wire.events)
    saved = worklist.load(group["key"])["steps"][0]
    items, opts, state = sessions.load(worklist.record_path(saved))
    assert state == "complete" and opts["conditionsFrom"] == row
    nm, (_, x, _, _) = items[0]
    assert len(x) == (50 if tech == "cv" else 80)
    assert nm.source["方案折算电位 / V vs. RHE"][0] == pytest.approx(
        float(row["fields"]["ei"]) + 0.005, abs=5e-7
    )
    trace = nm.metadata["样品采集核查"]
    assert trace["ratio"] == ratio and trace["series"]["request_hex"] == native.request.hex()
    assert trace["digital_setpoint_V"] == trace["quiet_setpoint_V"] == step_levels.startup(native, ratio)
    assert (
        trace["scan_levels"]
        == nm.metadata["扫描数字设定（实际参比）"]
        == step_levels.sweep_levels(native, ratio)
    )
    assert trace["scan_levels"]["scanStartV"] != trace["digital_setpoint_V"]
    assert trace["scan_levels"]["scanLowV"] != program["scanLowV"]


def test_device_specific_initial_potential_outside_review(api, sample, monkeypatch):
    row = design("lsv")
    limit = 3.44953
    _, p, ratio = prepare(api, sample, monkeypatch, row, lower=limit)
    _, program, audit = sample_route.resolve(row)
    actual = native_program.adc(audit["operationalPlan"], ratio=ratio)
    assert step_levels.startup(actual, ratio) < limit < program["previewSetpointV"]
    _, out = finished(api, p, next_(api, p))
    assert "扫描电位超出保护范围" in out["error"], out
    (wire,) = sample[0]
    assert wire.at < 33 and not wire.started
    assert not api.call("deviceQueueAdvance", p)["ok"]


@pytest.mark.parametrize("damage", ["voltage", "calibration", "packet", "display"])
def test_modified_voltage_receipt_blocks_queue(api, sample, monkeypatch, damage):
    _, p, _ = prepare(api, sample, monkeypatch, design("cv"))
    inspect = sample_receipt.inspect

    def corrupt(group, step, items, settings, state, summary):
        nm = items[0][0]
        trace = nm.metadata["样品采集核查"]
        if damage == "voltage":
            trace["scan_levels"]["scanHighV"] += 0.001
        elif damage == "calibration":
            trace["ratio"] = 1.0
        elif damage == "packet":
            setup = next(s for s in trace["steps"] if s["slot"] == 74)
            setup["request_hex"] = "4a0001000100"
        else:
            nm.source["方案折算电位 / V vs. RHE"][0] += 0.001
        return inspect(group, step, items, settings, state, summary)

    monkeypatch.setattr(sample_receipt, "inspect", corrupt)
    _, out = finished(api, p, next_(api, p))
    assert out["error"] and len(sample[0]) == 1
    assert not api.call("deviceQueueAdvance", p)["ok"]


def test_sweep_step_rounding_keeps_legacy_records_readable():
    row = scan("lsv")
    row["fields"].update(si="10")
    p, _, a = sample_route.resolve(row)
    coeff = dict(zero=0.0, gain=1.0)
    bounds = sample_route.scan_bounds(a["operationalPlan"]["fields"])
    spec = sample_route.channel(p, a, coeff)
    old = sample_route.channel(p, a, coeff, arithmetic=sample_route.ADC_ARITHMETIC)
    assert next(sweep(spec, *bounds)) == pytest.approx(bounds[0] - 0.005)
    assert next(sweep(old, *bounds)) == pytest.approx(bounds[0] - 0.004)


def test_program_keeps_exact_integer_distance_when_binary32_shortens_a_leg():
    row = scan("lsv")
    row["fields"].update(ei="6.179454", ef="9.049454", si="10", v=".5")
    _, p, _ = sample_route.resolve(row)
    assert p["legacyLengths"] == [28699, 28699]
    assert p["scanLengths"] == [28700, 28700]
    assert p["scanLengthUnitMV"] == 0.1
    assert p["points"] * p["conversions"] == 28700
    row["fields"].update(ei="-7.5", ef="8")
    with pytest.raises(ValueError, match="跨度"):
        sample_route.resolve(row)
