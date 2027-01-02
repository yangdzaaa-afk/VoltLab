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


@pytest.mark.parametrize(
    "tech,fields,mode,reads,n,first,last",
    [
        ("cv", dict(si=".3", v="50", eh=".2602", el=".2362", endE=".2521"), 6, 3, 167, 0.25, 0.2518),
        ("cv", dict(si="2", v="5000", endE=".23"), 3, 1, 130, 0.251, 0.229),
        ("lsv", dict(si="10", v="24000"), 3, 1, 20, 0.246, 0.056),
    ],
)
def test_fine_and_direct_sweeps_reopen_all_words(api, sample, tech, fields, mode, reads, n, first, last):
    calls, rows = sample
    row = scan(tech)
    row["fields"].update(fields)
    rows[:] = [row]
    offer = ok(api, "deviceQueueReview", dict(title="Ramp", samples=rows))
    program = offer["steps"][0]["plan"]["program"]
    assert (program["mode"], program["points"], program["conversions"]) == (mode, n, reads)
    assert not program["hardwareVerified"]
    permit = confirmed(api, offer)
    _, result = finished(api, permit, next_(api, permit))
    assert result["done"] == 1 and not result["error"], result
    (wire,) = calls
    assert wire.index == n * reads and wire.at == len(wire.events)
    step = worklist.load(offer["key"])["steps"][0]
    items, opts, state = sessions.load(worklist.record_path(step))
    assert state == "complete" and opts["conditionsFrom"] == row
    [(nm, (_, x, _, _))] = items
    plotted = nm.source["方案折算电位 / V vs. RHE"]
    assert len(x) == n and (plotted[0], plotted[-1]) == pytest.approx((first, last), abs=2e-7)
    for i in range(reads):
        width = 5 if mode == 6 else 2
        key = f"原码字节 {i * width + 1}–{(i + 1) * width} / LE"
        assert [int(v).to_bytes(width, "little") for v in nm.source[key]] == wire.words[i::reads]
    if tech == "cv":
        assert set(nm.source["扫描段号"]) == {1, 2, 3}


@pytest.mark.parametrize("sample", ["trip"], indirect=True)
@pytest.mark.parametrize("rate,step,full", [("21", ".2", 2), ("5000", "2", 5)])
def test_window_trip_blocks_queue(api, sample, rate, step, full):
    calls, rows = sample
    rows[0] = scan("cv")
    rows[0]["fields"].update(si=step, v=rate)
    offer = ok(api, "deviceQueueReview", dict(title="Trip", samples=rows))
    permit = confirmed(api, offer)
    _, result = finished(api, permit, next_(api, permit))
    (wire,) = calls
    assert result["state"] == "stopped" and result["error"]
    assert not api.call("deviceQueueAdvance", permit)["ok"]
    trace = api._session.trace
    assert trace["closed"] and trace["exit_sequence"] == "sent"
    assert wire.at == len(wire.events) and api._session.count == full
    assert trace["series"]["rejected"]["raw_hex"] == wire.words[5].hex()
    if step == ".2":
        assert trace["series"]["window_prefix_hex"] == wire.words[4].hex()


@pytest.mark.parametrize("tech", ["cv", "lsv"])
def test_fast_buffer_has_preview_but_no_live_current_protection(api, sample, tech):
    calls, rows = sample
    row = scan(tech)
    row["fields"].update(si="2", v="6000.01")
    rows[:] = [row]
    p = native_program.describe(row)
    assert p["mode"] == 1 and p["readout"] == "buffered" and not p["dispatchable"]
    assert p["encoding"] == "primary" and p["reads"] == 1
    for method, args in (
        ("deviceQueueReview", dict(title="No output", samples=rows)),
        ("instrumentPlanReview", dict(row=row, scope="sample")),
    ):
        denied = api.call(method, args)
        assert not denied["ok"] and "缓冲回读" in denied["error"], denied
    assert not calls
    row["fields"]["v"] = "6000"
    assert sample_route.resolve(row)[1]["mode"] == 3


@pytest.mark.parametrize(
    "fields,reason",
    [
        (dict(si=".25"), "0.1 mV"),
        (dict(si=".5", auto="on", v="5"), "固定灵敏度"),
        (dict(si=".5", v="200"), "逐级采样窗"),
        (dict(si=".5", endE=".2501"), "指定终点"),
        (dict(si=".1", eh="3.55", el="-3.05"), "0.2 mV"),
        (dict(si=".4", aux="on"), "接收窗"),
    ],
)
def test_fine_cv_incompatible_fields_are_not_snapped(fields, reason):
    row = scan("cv")
    row["fields"].update(fields)
    with pytest.raises(ValueError, match=reason):
        sample_route.resolve(row)
    assert fields.items() <= row["fields"].items()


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
