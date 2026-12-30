"""Offline experiment input scales must not change physical setpoints implicitly."""

import json

import numpy as np
import pytest

from tests.experiments.test_station import setup_row
from voltlab.experiments.current_units import CONTROLLED, current_rebase
from voltlab.experiments.methods import METHODS
from voltlab.experiments.station import (
    program,
    rebase,
    reference_offset,
    resolve_drive,
    resolve_stages,
    resolve_timed,
    validate,
)
from voltlab.reporting.preview import waveform
from voltlab.workflow.projects import _draft


@pytest.mark.parametrize("method", METHODS)
def test_all_methods_can_plan_raw_without_reference_information(method):
    row = dict(setup_row(method), basis="raw", ref=dict(kind="", temp="", ph="", offset=""))
    known = program(dict(row, ref=dict(kind="total", offset=0)))
    raw = program(row)
    assert raw["shift"] is None and known["shift"] == 0
    np.testing.assert_allclose(raw["x"], known["x"])
    np.testing.assert_allclose(raw["y"], known["y"])
    assert raw["duration"] == known["duration"] and raw["samples"] == known["samples"]
    assert all(v[0] is None and v[1] == known["values"][k][1] for k, v in raw["values"].items())
    assert "RHE" not in raw["axis"]
    assert validate([row])[0]["shift"] is None


@pytest.mark.parametrize(
    "ref", [None, {}, dict(kind="ags", temp=25, ph=""), dict(kind="total", offset="")]
)
def test_missing_reference_is_not_zero_and_rhe_input_is_not_reinterpreted(ref):
    row = dict(setup_row("it"), basis="raw", ref=ref)
    assert reference_offset(row) is None
    assert rebase(row, "raw") == row["fields"]
    assert resolve_timed(row)["level"] == float(row["fields"]["ei"])
    with pytest.raises(ValueError, match="RHE 输入"):
        rebase(row, "rhe")
    rhe = dict(row, basis="rhe")
    with pytest.raises(ValueError, match="RHE 输入"):
        program(rhe)
    with pytest.raises(ValueError, match="RHE 输入"):
        resolve_timed(rhe)
    with pytest.raises(ValueError, match="RHE 输入"):
        rebase(rhe, "raw")


def test_zero_shift_is_distinct_from_unknown_in_serialized_preview():
    row = dict(setup_row("lsv"), basis="raw", ref={})
    unknown = waveform(row)
    json.dumps(unknown, allow_nan=False)
    assert unknown["shift"] is None
    assert unknown["axis"] == "Potential (V vs. Ref)"
    assert unknown["values"]["ei"] == [None, float(row["fields"]["ei"])]
    zero = waveform(dict(row, ref=dict(kind="total", offset="0")))
    assert zero["values"]["ei"][0] == zero["values"]["ei"][1]
    assert zero["shift"] == 0 and "RHE" in zero["axis"]


def test_absolute_potential_rebase_preserves_increments_and_actual_setpoints():
    r = dict(setup_row("dpv"), ref=dict(kind="total", offset=0.6))
    fields = r["fields"]
    raw = rebase(r, "raw")
    assert float(raw["ei"]) == pytest.approx(float(fields["ei"]) - 0.6)
    for key in ("si", "amp", "width", "period", "sample", "qt", "sens"):
        assert raw[key] == fields[key]
    np.testing.assert_allclose(program(r)["y"], program(dict(r, basis="raw", fields=raw))["y"])
    assert rebase(dict(r, basis="raw", fields=raw), "rhe") == fields
    step = dict(setup_row("step"), basis="raw", ref={})
    _, desc, _ = resolve_stages(step)
    assert desc["initial"] == float(step["fields"]["ei"])


@pytest.mark.parametrize("method", sorted(CONTROLLED))
def test_density_and_absolute_current_have_same_physical_program(method):
    row = dict(setup_row(method), area="0.5")
    density_fields = current_rebase(row, "density")
    density = dict(row, currentBasis="density", fields=density_fields)
    absolute = program(row)
    scaled = program(density)
    np.testing.assert_allclose(scaled["y"] * 0.5, absolute["y"])
    np.testing.assert_allclose(scaled["x"], absolute["x"])
    assert scaled["duration"] == absolute["duration"]
    assert scaled["samples"] == absolute["samples"]
    assert scaled["recording"] == absolute["recording"]
    assert "cm⁻²" in scaled["axis"] and "cm²" in scaled["notes"][0]
    assert current_rebase(density, "absolute") == row["fields"]
    for key in ("el", "eh", "ei", "ef", "dt", "qt", "sens"):
        if key in row["fields"]:
            assert density_fields[key] == row["fields"][key]


def test_density_requires_area_and_converts_current_not_reference_or_time():
    row = dict(setup_row("cpcr"), basis="raw", ref={}, area="0.5", currentBasis="density")
    row["fields"].update(current="-10", final="10", rate="2")
    raw = current_rebase(row, "absolute")
    assert (raw["current"], raw["final"], raw["rate"]) == ("-5", "5", "1")
    assert raw["el"] == row["fields"]["el"] and raw["dt"] == row["fields"]["dt"]
    expected = resolve_drive(dict(row, currentBasis="absolute", fields=raw))
    assert resolve_drive(row) == expected
    assert program(row)["duration"] == pytest.approx(10)
    with pytest.raises(ValueError):
        program(dict(row, area=""))
    with pytest.raises(ValueError):
        program(dict(row, area="0"))
    assert row["fields"]["current"] == "-10"  # no mutation


def test_step_table_duration_text_preserved_and_legacy_draft_remains_absolute():
    r = dict(setup_row("istep"), area="0.5", currentBasis="density")
    r["fields"]["currents"] = "-10:0.00250,2:2.000"
    assert current_rebase(r, "absolute")["currents"] == "-5:0.00250,1:2.000"
    # Legacy plan JSON without an input-unit tag always means absolute mA.
    assert current_rebase(setup_row("cpcr"), "absolute") == setup_row("cpcr")["fields"]
    draft = dict(r, basis="raw", ref=dict(kind="", ph="", temp="", offset=""))
    _draft(draft)


def test_macro_preserves_raw_values_and_density_template_is_converted():
    from voltlab.experiments.macro_import import parse_macro

    source = b"tech:i-t\nei=-.95\nsi=1\nqt=120\nabortq=3\nrun\nsave:sample"
    raw = parse_macro(source, "synthetic.txt", {})["runs"][0]["row"]
    assert raw["basis"] == "raw" and raw["fields"]["ei"] == "-0.95"
    assert program(raw)["shift"] is None
    template = dict(setup_row("cpcr"), basis="raw", ref={}, area="0.5", currentBasis="density")
    template["fields"].update(current="-10", final="10", rate="2")
    report = parse_macro(b"run\nsave:copied", "synthetic.txt", {}, template=template)
    row = report["runs"][0]["row"]
    assert row is not None, report["runs"][0]["error"]
    assert row["fields"]["current"] == "-5"
    assert row["fields"]["final"] == "5"
    assert row["fields"]["rate"] == "1"
    assert row.get("currentBasis", "absolute") == "absolute"


def test_batch_report_keeps_density_inputs_and_physical_current(tmp_path, monkeypatch):
    import io

    from openpyxl import load_workbook

    from voltlab.desktop.app import Api
    from voltlab.formats.dataio import TraceName
    from voltlab.reporting.worklist_report import export
    from voltlab.workflow import sessions, worklist
    from voltlab.workflow.pipeline import prepare

    # Synthetic saved record only. No device connection or capture.
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    name = TraceName("synthetic-cpcr")
    name.technique = "CPCR"
    x = np.arange(1.0, 21.0)
    api._add([(name, ("V", x, np.linspace(0.1, 0.2, len(x)), None))])
    row = dict(
        setup_row("cpcr"),
        basis="raw",
        ref=dict(kind="total", offset="0"),
        area="0.5",
        currentBasis="density",
    )
    row["fields"].update(current="-10", final="10", rate="2")
    reviewed = api._dispatch(
        "batchReview",
        dict(title="synthetic", rows=[row], bindings=[dict(id=0, sample="sample", mode="raw")]),
    )
    key = reviewed["key"]
    api._dispatch("batchConfirm", dict(key=key, ack=True))
    try:
        assert api._dispatch("batchNext", dict(key=key, seconds=0))["state"] == "complete"
        wb = load_workbook(io.BytesIO(export(worklist.load(key), "xlsx", prepare)))
        payload = json.loads(wb["实验与分析条件"]["K2"].value)
        assert payload["currentBasis"] == "density" and payload["areaCm2"] == "0.5"
        assert payload["inputFields"]["current"] == "-10"
        assert payload["physicalFields"]["current"] == "-5"
        assert payload["physicalFields"]["rate"] == "1"
    finally:
        if api._session:
            api._session.close()


def test_density_area_edit_keeps_density_and_explicitly_updates_actual_current():
    r = dict(setup_row("cpcr"), area="0.5", currentBasis="density")
    r["fields"].update(current="-10", final="10", rate="1")
    a, b = resolve_drive(r), resolve_drive(dict(r, area="1.0"))
    assert (a.start_ma, a.end_ma, a.rate) == pytest.approx((-5, 5, 0.5))
    assert (b.start_ma, b.end_ma, b.rate) == pytest.approx((-10, 10, 1))
    np.testing.assert_allclose(program(r)["y"], program(dict(r, area="1.0"))["y"])
    assert "面积变化会重新计算实际电流" in " ".join(program(r)["notes"])
    assert r["area"] == "0.5" and r["currentBasis"] == "density"


@pytest.mark.parametrize(
    "ref",
    [
        {"kind": "total", "offset": True},
        {"kind": "she", "offset": False, "ph": "", "temp": 25},
        {"kind": "ag3", "temp": 200, "ph": ""},
        {"kind": "ag3", "temp": "", "ph": "oops"},
        {"kind": "total", "offset": 10**1000},
    ],
)
def test_present_invalid_reference_fields_are_not_silently_treated_as_missing(ref):
    with pytest.raises(ValueError):
        reference_offset(dict(setup_row("it"), basis="raw", ref=ref))
