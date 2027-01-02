"""Real editor designs and pure wire encoders. No connection or startup token."""

import json
from copy import deepcopy
from hashlib import sha256

import pytest

from tests.desktop.test_planned_capture import plan
from tests.experiments.test_station import setup_row
from tests.fixtures.we1 import COEFF
from tools.verify.acquisition.modulation_preview import examples
from tools.verify.acquisition.we1_editor import CASES, design
from voltlab.acquisition import we1_check
from voltlab.acquisition.checks import noise
from voltlab.desktop.controllers import capture, planned_capture, planning
from voltlab.desktop.controllers.plan_status import EDITOR_WE1, FIXED, status
from voltlab.experiments.methods import METHODS
from voltlab.experiments.native_program import describe
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.experiments.station import rebase


def preview(row):
    before = deepcopy(row)
    report = status(compile_operating_plan(row))
    assert row == before
    assert report["dispatchable"] is report["sampleAllowed"] is False
    assert "token" not in json.dumps(report, allow_nan=False)
    return report


@pytest.mark.parametrize("detail", ["full", "zoom"])
@pytest.mark.parametrize(
    "case", ["pulse-scv", "pulse-tafel", "pulse-hmv", "strip", "pulse-ssf", "pulse-ipad", "pulse-ftacv"]
)
def test_window_view_flags_are_not_instrument_options(monkeypatch, detail, case):
    row = design(case)
    received = []
    monkeypatch.setattr(planning, "waveform", lambda p: received.append(p["detail"]) or {})
    payload = dict(row, paper={}, detail=detail)
    report = planning.preview_wave(None, None, payload)
    assert received == [detail] and report["coordinateAudit"]["inputPlan"] == row
    diagnostics = preview(row)
    assert any(route["matches"] for route in diagnostics["routes"])
    if row["tech"] == "psa":
        from voltlab.experiments import sample_route

        current = report["nativeProgram"]
        plan, program, _ = sample_route.resolve(row)
        assert current["samplePlan"] == dict(matches=True, points=program["points"])
        assert not current["routes"] and not current["sampleAllowed"] and not current["dispatchable"]
        assert current["nominalPoints"] is None and program["ending"] == current["ending"]
        assert current["encoding"] == diagnostics["encoding"] == "calibration"
        coeff = dict(channel=1, span=plan.span, zero=0.0, gain=1.0)
        assert describe(row, coeff=coeff)["bodySha256"] == sha256(plan.request(coeff)).hexdigest()
    elif row["tech"] in ("scv", "tafel", "ipad", "ftacv", "ssf", "hmv"):
        current = report["nativeProgram"]
        assert current["samplePlan"] == dict(matches=True, points=diagnostics["points"])
        assert current["routes"] == [] and not current["sampleAllowed"] and not current["dispatchable"]
        if row["tech"] == "hmv":
            from voltlab.experiments import sample_route

            assert current["encoding"] == "calibration"
            native, p, _ = sample_route.resolve(row)
            assert describe(row, coeff=dict(ratio=1.0))["bodySha256"] == p["requestSha256"]
            assert native.zero
        elif row["tech"] == "ftacv":
            from voltlab.experiments import sample_route

            assert current["encoding"] == diagnostics["encoding"] == "calibration"
            assert current["required"] == diagnostics["required"]
            calibrated = describe(row, coeff=dict(ratio=1.0, waveFactor=1.0))
            native, program, _ = sample_route.resolve(row)
            assert calibrated["bodySha256"] == program["requestSha256"]
            assert (
                calibrated["waveformSha256"]
                == sha256(b"".join(a + b for a, b in native.grid.tables)).hexdigest()
            )
        else:
            assert current["bodySha256"] == diagnostics["bodySha256"]
    else:
        assert report["nativeProgram"] == diagnostics
    bad = planning.preview_wave(None, None, dict(payload, unknownControl=True))["nativeProgram"]
    assert bad["encoding"] == "unmapped" and not any(route["matches"] for route in bad["routes"])


def test_nonzero_rotation_needs_its_own_calibrated_table_and_does_not_match_zero_rpm():
    row, _ = examples()
    report = preview(row)
    assert not any(r["matches"] for r in report["routes"])
    assert report["encoding"] == "calibration" and report["rotationTableWords"] == 200
    assert (report["rotationMinRPM"], report["rotationMaxRPM"]) == (100, 900)
    assert report["intervalS"] == 1.2 and report["points"] == 15
    info = describe(row, coeff=dict(ratio=1.0))
    assert info["primarySlots"] == [51] and not info["dispatchable"]
    row["fields"]["rpm"] = "625"
    changed = describe(row, coeff=dict(ratio=1.0))
    assert changed["bodySha256"] == info["bodySha256"]
    assert changed["waveformSha256"] != info["waveformSha256"]
    assert describe(row, coeff=dict(ratio=0))["encoding"] == "unmapped"


def test_stripping_preview_is_not_a_stop_time_or_sample_count():
    _, row = examples()
    report = preview(row)
    assert report["routes"] == [dict(scope="we1-dummy-only", matches=True, sampleLimit=None)]
    assert report["ending"] == "device-tagged-end" and report["nominalPoints"] is None
    assert report["depositionSeconds"] == 2 and report["strippingIntervalSeconds"] == 0.01
    assert report["strippingCurrentMA"] == 0.02 and report["previewOnlySeconds"] == 4
    assert describe(row, coeff={"ratio": 1.0})["encoding"] == "calibration"
    coeff = dict(channel=1, span=report["inputSpanV"], zero=0.0, gain=1.0)
    result = describe(row, coeff=coeff)
    assert result["primarySlots"] == [28] and not result["dispatchable"]
    row["fields"]["duration"] = "42"
    changed = describe(row, coeff=coeff)
    assert changed["bodySha256"] == result["bodySha256"] and changed["previewOnlySeconds"] == 42
    assert preview(row)["routes"] == report["routes"]
    row["fields"]["current"] = "0.03"
    assert describe(row, coeff=coeff)["bodySha256"] != result["bodySha256"]
    assert not any(route["matches"] for route in preview(row)["routes"])


def test_six_scan_segments_keep_the_user_step_instead_of_the_small_fixture_limit():
    row = design("cv-rate")
    row["fields"]["cl"] = "6"
    result = preview(row)
    assert result["encoding"] == "primary" and result["points"] == 4800
    assert any(x["scope"] == "external-we1-only" and x["matches"] for x in result["routes"])


def test_method_evidence_is_explicit_and_scope_is_not_inferred(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Preview tried to access a device or issue an offer")

    monkeypatch.setattr(planning, "candidates", forbidden)
    monkeypatch.setattr(planning, "probe", forbidden)
    monkeypatch.setattr(planned_capture, "review", forbidden)
    monkeypatch.setattr(capture, "_idle", forbidden)
    assert len(EDITOR_WE1) == 29 and "hmv" in EDITOR_WE1
    assert set(METHODS) == EDITOR_WE1 | FIXED.keys()
    rows = [design(k) for k in CASES] + [plan("ocp"), plan("ecn")]
    assert {row["tech"] for row in rows} == set(METHODS)
    for row in rows:
        report = preview(row)
        assert report["editable"] and report["fieldCount"] == len(row["fields"])
        assert report["encoding"] in ("primary", "calibration")
        assert ("bodySha256" in report) == (report["encoding"] == "primary")
        assert any(route["matches"] for route in report["routes"])
        assert report["methodEvidence"] == FIXED.get(row["tech"], "editor-we1")
    for tech in METHODS:
        preview(setup_row(tech))


@pytest.mark.parametrize("key", ["cv-rate", "lsv-slow", "it-hour", "phases", "steps", "ramp", "strip"])
def test_primary_matches_driver_at_identical_calibration_with_or_without_reference(key):
    row = design(key)
    if key == "strip":
        cfg = planned_capture.resolve(row)[0]["we1"]
    else:
        cfg = capture._resolve_we1_plan(row)[0]
    prog = we1_check.program(**we1_check.configuration(cfg))
    packet = prog.request(COEFF) if callable(prog.request) else prog.request
    if callable(prog.request):
        assert describe(row)["encoding"] == "calibration"
    row.update(ref=dict(kind="total", offset=0.3))
    shifted = dict(row, basis="rhe", fields=rebase(row, "rhe"))
    for design_row in (row, shifted):
        assert describe(design_row, coeff=COEFF)["bodySha256"] == sha256(packet).hexdigest()


def test_density_converts_once_before_sign_and_load_check():
    row = design("phases")
    density = dict(
        row, currentBasis="density", area="2", fields=dict(row["fields"], current="-.15", anodic=".1")
    )
    assert describe(density, coeff=COEFF)["bodySha256"] == describe(row, coeff=COEFF)["bodySha256"]
    assert any(x["scope"] == "external-we1-only" and x["matches"] for x in preview(density)["routes"])


def test_primary_is_not_a_load_or_a_license(monkeypatch):
    row = design("cv-rate")
    row["fields"].update(si="2", sens="1e-12")
    monkeypatch.setattr(planning, "waveform", lambda p: {})
    result = planning.preview_wave(None, None, dict(row, paper={}))["nativeProgram"]
    assert result["points"] == 2000 and result["reads"] == 2
    assert result["primarySlots"] == [13] and all(not x["matches"] for x in result["routes"])
    assert result["methodEvidence"] == "editor-we1" and not result["sampleAllowed"]


def test_fixed_frequency_compiler_preserves_requested_and_synthesized_clock():
    row = design("bias")
    row["fields"].update(freq="2500")
    result = preview(row)
    assert result["primarySlots"] == [99] and result["frequencyHz"] == [2500]
    assert result["synthesizedFrequencyHz"] == 13421 * 50_000_000 / 2**28
    assert result["sampleClockTicks"] > 0
    assert any(x["matches"] for x in result["routes"])


@pytest.mark.parametrize("hz,word,ticks", [(10000, 53687, 188), (2500.5, 13424, 166)])
def test_sample_fixed_clocks_do_not_extend_fixture_routing(hz, word, ticks):
    row = design("bias")
    row["fields"].update(freq=str(hz))
    result = preview(row)
    assert result["encoding"] == "primary" and result["primarySlots"] == [99]
    assert result["frequencyHz"] == [hz] and result["sampleClockTicks"] == ticks
    assert result["synthesizedFrequencyHz"] == word * 50_000_000 / 2**28
    assert not any(x["matches"] for x in result["routes"])


def test_low_frequency_uses_integrated_and_interleaved_slots():
    result = preview(design("low"))
    assert result["packetCount"] == result["points"] == len(result["synthesizedHz"]) == 16
    assert result["primarySlots"] == [53, 100] and set(result["windowBytes"]) == {50, 6144}


def test_current_only_ecn_primary_uses_the_calibrated_driver_body():
    row = plan("ecn")
    point = noise.build("I", 0.25, 40, first=COEFF)
    assert preview(row)["bodySha256"] == sha256(point.request).hexdigest()


@pytest.mark.parametrize(
    "key,fields",
    [
        ("lsv-automatic", dict(v="11")),
        ("cv-cycles", dict(auto="on")),
        ("cv-automatic", dict(v="11")),
        ("cv-rate", dict(cl="321")),
        ("cv-rate", dict(v="500001")),
        ("bias", dict(freq="26.5", zcycles="2")),
        ("be-limit", dict(preTime="0.0001")),
    ],
)
def test_unsupported_options_are_visible_not_rounded_or_replaced(key, fields):
    row = design(key)
    row["fields"].update(fields)
    result = preview(row)
    assert result["encoding"] == "unmapped" and result["reason"] and "bodySha256" not in result
    assert not any(x["matches"] for x in result["routes"])


@pytest.mark.parametrize(
    "step,mode,route,count,expected",
    [
        ("1", 1, "buffered", 4000, "44b09b28b813db6e9fb26e911c3c1fbc0e1a10bb2ff8de9aacc671d76c55e06c"),
        ("2", 3, "stream", 2000, "d0c3eb72acc316488dd1360332f696660d2c11affdca260927a0ea688364c853"),
    ],
)
def test_fast_sweep_preview_matches_native_without_authorizing_buffered_output(
    step, mode, route, count, expected
):
    from voltlab.experiments import sample_route

    # 21.02 receiver replay of the same five-leg synthetic sweep on both
    # sides of the readout switch. A known request alone cannot start USB.
    row = design("cv-rate")
    row["fields"].update(v="4000", si=step)
    result = preview(row)
    assert result["encoding"] == "primary" and result["primarySlots"] == [13]
    assert (result["mode"], result["readout"], result["points"]) == (mode, route, count)
    assert result["bodySha256"] == expected
    assert not any(x["matches"] for x in result["routes"])
    if route == "buffered":
        with pytest.raises(ValueError, match="缓冲回读"):
            sample_route.resolve(row)
    else:
        native, program, _ = sample_route.resolve(row)
        assert native.timing.count == count and program["mode"] == 3


def test_sub_millisecond_pre_settings_use_the_native_elapsed_clock():
    from voltlab.experiments import sample_route

    row = design("be-limit")
    row["fields"].update(preTime="0.5005")
    result = preview(row)
    assert result["encoding"] == "calibration" and result["prePoints"] == 6
    assert not any(x["matches"] for x in result["routes"])
    native = describe(row, coeff=dict(ratio=1.0))
    assert (
        native["encoding"] == "primary" and native["primarySlots"] == [27] and not native["dispatchable"]
    )
    plan, review, audit = sample_route.resolve(row)
    assert review["preSeconds"] == 0.5005 and plan.pre.count == 6
    assert audit["inputPlan"]["fields"]["preTime"] == "0.5005"


def test_above_stream_rate_keeps_buffered_preview_separate_from_sample_dispatch():
    from voltlab.experiments import sample_route

    row = design("cv-rate")
    row["fields"].update(v="25001")
    result = preview(row)
    assert (result["encoding"], result["primarySlots"]) == ("primary", [13])
    assert (result["mode"], result["readout"], result["points"]) == (1, "buffered", 4000)
    assert result["scanRateVPerS"] == pytest.approx(25.001, abs=1e-6)
    assert result["dispatchable"] is False and not any(x["matches"] for x in result["routes"])
    with pytest.raises(ValueError, match="缓冲回读"):
        sample_route.resolve(row)
