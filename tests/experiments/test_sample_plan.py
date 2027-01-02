"""Native-boundary preparation only; no call may discover or open hardware."""

import hashlib
import json
import subprocess
import sys
from copy import deepcopy

import pytest

from tests.acquisition import test_dummy
from tests.experiments.test_station import setup_row
from voltlab.acquisition import chi660, dummy, link660
from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.requests import check_method_slot, inspect_request
from voltlab.experiments.sample_plan import _bench_equivalent, compile_sample_plan

bench = test_dummy.bench


@pytest.fixture(autouse=True)
def no_hardware(monkeypatch):
    def blocked(*a, **k):
        pytest.fail("offline plan cannot touch a physical device")

    monkeypatch.setattr(dummy, "isolated", blocked)
    monkeypatch.setattr(dummy, "acquire", blocked)
    monkeypatch.setattr(chi660, "isolated", blocked)
    monkeypatch.setattr(link660, "candidates", blocked)


def raw_plan(method, **fields):
    row = setup_row(method)
    row["basis"] = "raw"
    row["ref"] = {}
    row["fields"].update(qt="0", **fields)
    return row


@pytest.mark.parametrize("up", [True, False])
@pytest.mark.parametrize("segments", [1, 2, 3, 4])
def test_cv_vertices_and_final_direction(up, segments):
    row = setup_row("cv")
    row["ref"] = {"kind": "total", "offset": 0.8}
    row["fields"].update(
        ei=".8", el=".79", eh=".81", v="20", cl=str(segments), pn="p" if up else "n", qt="0"
    )
    result = compile_sample_plan(row)
    nominal = result["nominal"]
    assert nominal["sampleCount"] == 10 + (segments - 1) * 20
    assert nominal["endV"] == (0.01 if up == bool(segments % 2) else -0.01)
    assert nominal["acquisitionDurationS"] == pytest.approx(nominal["sampleCount"] * 0.05)
    assert result["hostInputEvidence"]["float32"]["0x15D8"] == single(0.01 if up else -0.01)
    if segments == 2:
        expected = dummy.sweep_check("CV", 10, 20, up)
        assert (
            result["benchPrimaryAudit"]["primaryBodySha256"]
            == hashlib.sha256(expected.request).hexdigest()
        )
    else:
        assert result["benchPrimaryAudit"] is None
    row["fields"]["endE"] = ".805" if segments == 1 and up else ".795" if segments == 1 else ".8"
    partial = compile_sample_plan(row)
    assert partial["benchPrimaryAudit"] is None and not partial["dispatchable"]
    assert partial["nominal"]["sampleCount"] == (5 if segments == 1 else nominal["sampleCount"] - 10)


def test_centered_lsv_does_not_report_an_unshifted_fixed_request():
    row = raw_plan("lsv", ei="-0.01", ef="0.01", v="20", si="1", openCircuit="on")
    plan = compile_sample_plan(row)
    assert plan["hostInputEvidence"]["integer"]["0xFC8"] == 1
    assert plan["nominal"]["openCircuitSpanV"] == 0.02
    assert plan["benchPrimaryAudit"] is None


def test_rhe_lsv_is_converted_only_once():
    row = setup_row("lsv")
    row["ref"] = {"kind": "total", "offset": 0.8}
    row["fields"].update(ei="0.6", ef="1.0", v="50", si="1")
    plan = compile_sample_plan(row)
    assert plan["rawFields"]["ei"] == -0.2 and plan["rawFields"]["ef"] == 0.2
    assert plan["referenceOffsetV"] == 0.8 and plan["referenceScale"] == "raw"
    assert plan["nominal"]["sampleCount"] == 400
    assert plan["nominal"]["scanRateVPerS"] == 0.05
    assert plan["nominal"]["stepV"] == 0.001 and plan["nominal"]["intervalS"] == 0.02
    assert plan["nominal"]["durationS"] == pytest.approx(10)
    assert plan["nominal"]["actualHardwareCountVerified"] is False
    host = plan["hostInputEvidence"]
    assert host["float32"]["0x15CC"] == single(-0.2)
    assert host["float32"]["0x15D8"] == single(0.2)
    assert host["float32"]["0x15E8"] == single(0.05)
    assert host["float32"]["0x1604"] == single(0.001)
    assert host["integer"] == {"0x12F0": 1, "0x12FC": 3}
    assert plan["candidateRequestLayouts"] == [
        {"slot": 13, "wordCount": 37},
        {"slot": 14, "wordCount": 5},
    ]
    assert plan["benchPrimaryAudit"] is None and plan["externalRequestSequence"] is None
    assert plan["hardwareReady"] is plan["dispatchable"] is False
    # Caller changes can't alter an already prepared row.
    row["fields"]["ei"] = "5"
    assert plan["inputPlan"]["fields"]["ei"] == "0.6"


def test_it_cutoff_and_missing_reference_are_not_hardware_evidence():
    row = raw_plan("it", ei="-0.25", duration="60", dt="0.1", charge="1.5")
    plan = compile_sample_plan(row)
    assert plan["referenceOffsetV"] is None
    assert plan["nominal"]["setpointV"] == -0.25
    assert plan["nominal"]["sampleCount"] == 600
    assert plan["nominal"]["cutoff"] == {
        "timeS": 60.0,
        "chargeC": 1.5,
        "firstConditionTarget": True,
        "verifiedHardwareStop": False,
    }
    assert plan["hostInputEvidence"]["float32"]["0x1620"] == single(60.0)
    assert plan["candidateRequestLayouts"] == [{"slot": 26, "wordCount": 37}]
    assert plan["benchPrimaryAudit"] is None
    assert any("库仑量截止" in x for x in plan["unresolved"])


@pytest.mark.parametrize("width", [10, 20])
@pytest.mark.parametrize("rate", [10, 20, 50, 100])
@pytest.mark.parametrize("up", [True, False])
def test_exact_lsv_bench_primary_evidence(width, rate, up):
    mv = -width if up else width
    row = raw_plan("lsv", ei=str(mv / 1000), ef=str(-mv / 1000), v=str(rate), si="1")
    result = compile_sample_plan(row)
    audit = result["benchPrimaryAudit"]
    assert result["externalRequestSequence"] is None and not result["hardwareReady"]
    expected = dummy.sweep_check("LSV", width, rate, up)
    parsed = inspect_request(b"\x55\xaa" + expected.request, b"\x55\xaa")
    check_method_slot("LSV", parsed)
    assert audit["scope"] == "bounded-bench-native-replay-only"
    assert audit["slot"] == 13 and audit["wordCount"] == 37
    assert audit["samples"] == 2 * width and audit["intervalS"] == 1 / rate
    assert audit["primaryBodySha256"] == hashlib.sha256(expected.request).hexdigest()
    # Independent known fields in the existing native replay proof.
    assert parsed.words[0] == 32768 + 10 * mv and parsed.words[7] == 4
    assert parsed.words[15] == width * 2 and parsed.words[19] == 4
    assert parsed.words[25] == int(up)
    assert audit["priorExternalNegativeControlCovered"] and not audit["externalSequenceAvailable"]


@pytest.mark.parametrize("mv", [-10, 0, 5])
@pytest.mark.parametrize("n", [10, 35])
def test_exact_it_bench_primary_evidence(mv, n):
    plan = compile_sample_plan(raw_plan("it", ei=str(mv / 1000), dt="0.1", duration=str(n / 10)))
    audit = plan["benchPrimaryAudit"]
    expected = dummy.amperometry(mv, 0.1, n)
    parsed = inspect_request(b"\x55\xaa" + expected.request, b"\x55\xaa")
    assert audit["slot"] == 26 and audit["wordCount"] == 37
    assert audit["samples"] == n and audit["intervalS"] == 0.1
    assert audit["primaryBodySha256"] == hashlib.sha256(expected.request).hexdigest()
    assert parsed.words[0] == 32768 + 10 * mv and parsed.words[7] == 4
    assert parsed.words[15] == n and parsed.words[16] == 0
    assert audit["priorExternalNegativeControlCovered"] is (n == 10)


@pytest.mark.parametrize(
    "field_changes",
    [
        {"ei": "-0.010000001"},
        {"ef": "0.02"},
        {"si": "2"},
        {"qt": "0.1"},
        {"auto": "on"},
        {"aux": "on"},
        {"sens": "0.00010001"},
        {"v": "15"},
    ],
)
def test_nonmatching_lsv_never_rounds_to_bench_request(field_changes):
    row = raw_plan("lsv", ei="-0.01", ef="0.01", v="20")
    row["fields"].update(field_changes)
    plan = compile_sample_plan(row)
    assert plan["benchPrimaryAudit"] is None and plan["externalRequestSequence"] is None


@pytest.mark.parametrize(
    "fields",
    [
        {"duration": "0.81"},
        {"duration": "0.8"},
        {"charge": "1"},
        {"duration": "1.0", "scales": "2"},
        {"dt": "0.13"},
    ],
)
def test_nonmatching_it_does_not_get_bench_request(fields):
    row = raw_plan("it", ei="0", duration="1", dt="0.1")
    row["fields"].update(fields)
    plan = compile_sample_plan(row)
    assert not plan["benchPrimaryAudit"] and not plan["hardwareReady"]


def test_invalid_or_unknown_controls_refused():
    row = raw_plan("it", ei="0")
    with pytest.raises(ValueError, match="顶层"):
        compile_sample_plan(dict(row, port="COM7"))
    row["fields"]["ir"] = "1"
    with pytest.raises(ValueError, match="尚未支持"):
        compile_sample_plan(row)
    del row["fields"]["ir"]
    row["fields"]["qt"] = False
    with pytest.raises(ValueError, match="布尔"):
        compile_sample_plan(row)
    row["fields"]["qt"] = "0"
    row["basis"] = "rhe"
    with pytest.raises(ValueError, match="完整参比"):
        compile_sample_plan(row)


def test_cli_compiles_four_measurement_rows_without_device(tmp_path):
    rows = [raw_plan("lsv", ei="-0.01", ef="0.01", v="20") for _ in range(3)]
    rows.append(raw_plan("it", ei="0.01", duration="1", dt="0.1"))
    rows[3]["waitBefore"] = "人工确认后再继续"
    source = tmp_path / "sequence.json"
    source.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    completed = subprocess.run(
        [sys.executable, "-X", "utf8", "-m", "tools.verify.acquisition.sample_plan", str(source)],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    result = json.loads(completed.stdout)
    assert [r["method"] for r in result] == ["LSV", "LSV", "LSV", "i-t"]
    assert result[3]["inputPlan"]["waitBefore"] == rows[3]["waitBefore"]
    assert [r["nominal"]["sampleCount"] for r in result] == [20, 20, 20, 10]
    assert all(r["nativeReplay"] == "not-requested" and not r["dispatchable"] for r in result)


@pytest.mark.parametrize("method", ["lsv", "it"])
def test_bench_proof_matches_actual_fake_transport_trace(bench, method):
    row = (
        raw_plan("lsv", ei="-0.02", ef="0.02", v="20")
        if method == "lsv"
        else raw_plan("it", ei="0.005", dt="0.1", duration="1")
    )
    result = compile_sample_plan(row)
    reference = _bench_equivalent(row, result["rawFields"], result["nominal"]["sampleCount"])
    assert reference is not None
    # The pre-existing fake peer checks all requests + wait/stop/exit paths.
    # It is an in-memory object, not a serial port or device discovery.
    go, points, log = bench
    channel = reference.channel(test_dummy.COEFF)
    raw = int(32768 * channel.divider).to_bytes(channel.size, "little")
    peer = test_dummy.Peer(reference, raw * reference.count)
    go(peer, reference)
    audit = result["benchPrimaryAudit"]
    assert len(points) == audit["samples"] and not peer.steps
    assert log["series"]["state"] == "complete" and log["exit_sequence"] == "sent"
    assert all(item["slot"] != 2 for item in log["steps"])
    assert any(item["slot"] == audit["slot"] for item in log["steps"])
    assert result["externalRequestSequence"] is None and not result["hardwareReady"]


@pytest.mark.parametrize(
    "dt,count,divider",
    [("0.5", 172800, 240000), ("1", 86400, 489999), ("2", 43200, 989999), ("10", 8640, 4990000)],
)
def test_24h_native_request_evidence_never_authorizes_acquisition(dt, count, divider):
    from voltlab.experiments.station import program

    row = raw_plan("it", ei="0.005", dt=dt, duration="86400", charge="")
    expected = program(row)["nativeLongItAudit"]
    result = compile_sample_plan(row)
    assert result["nativeLongItAudit"] == expected
    assert expected["plannedCount"] == count and expected["adcDivider"] == divider
    assert expected["adcWordBytes"] == expected["mode"] == 5
    assert expected["exactPrimarySettingsCaptured"] and expected["externalRouteObserved"]
    assert expected["initializedDisplayRows"] == 256000
    assert expected["initializedTimingField"] == 262120
    assert expected["syntheticDurationRows"] == count
    assert expected["syntheticVltRawRoundTrip"]
    assert "exceedsObservedCapacityField" not in expected
    assert not expected["dispatchable"] and not expected["hardwareReady"]
    assert not expected["adcPayloadVerified"] and not expected["fullLengthStorageVerified"]
    assert result["benchPrimaryAudit"] is None and result["externalRequestSequence"] is None
    assert not result["dispatchable"] and not result["hardwareReady"]
    row["fields"]["charge"] = "965"
    audit = compile_sample_plan(row)["nativeLongItAudit"]
    assert audit["chargeRequested"] and not audit["exactPrimarySettingsCaptured"]
    assert not audit["nativeChargeStopVerified"] and not audit["dispatchable"]
    assert audit["syntheticDurationRows"] is None and not audit["syntheticVltRawRoundTrip"]
    for field, value in [("ei", "0.004"), ("duration", "86398"), ("dt", "5"), ("sens", "0.001")]:
        other = deepcopy(row)
        other["fields"][field] = value
        assert "nativeLongItAudit" not in program(other)


def test_24h_preview_and_we1_time_limit_do_not_promise_unreachable_charge():
    from voltlab.desktop.app import Api

    row = raw_plan("it", ei="0.005", dt="2", duration="86400", charge="965")
    api = Api()
    try:
        result = api.call("wave", dict(row, paper={"font": "DejaVu Sans"}))
        assert result["ok"] and result["value"]["nativeLongItAudit"]["chargeRequested"]
        assert not result["value"]["nativeLongItAudit"]["dispatchable"]
        result = api.call("instrumentPlanReview", {"scope": "internal-resistor-only", "row": row})
        assert not result["ok"]
        result = api.call("instrumentPlanReview", {"scope": "external-we1-only", "row": row})
        assert result["ok"] and api._session is None
        review = result["value"]
        assert review["scope"] == "external-we1-only"
        assert review["ending"] == "host-it-charge-or-time"
        assert review["maximumDurationS"] == 86400 and review["maximumSamples"] == 43200
        assert review["program"]["interval"] == 2 and review["program"]["points"] is None
        assert review["chargeLimitC"] == 965
        assert review["guardChargeEstimateC"] == pytest.approx(8.64)
        row["fields"]["charge"] = ".1"
        result = api.call("instrumentPlanReview", {"scope": "external-we1-only", "row": row})
        assert result["ok"] and "guardChargeEstimateC" not in result["value"]
    finally:
        api._shutdown()
