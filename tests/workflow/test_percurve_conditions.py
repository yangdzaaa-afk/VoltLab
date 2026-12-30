"""Normalize only from each source's confirmed measurement conditions."""

from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.workflow.test_overlay_conditions import curve, known, settings
from voltlab.data import TraceName
from voltlab.data.conditions import analysis_defaults
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


@pytest.mark.parametrize(
    "other, shift",
    [(known("0.7", 2), 0.7), ({"basis": "rhe", "area": "2"}, 0), (known("0", 2), 0)],
)
def test_known_heterogeneous_curves_have_one_physical_axis(other, shift):
    items = [curve("one", known()), curve("other", other)]
    before = [(n.metadata.copy(), x.copy(), y.copy()) for n, (_, x, y, _) in items]
    o = settings()
    labels, rows, notes = prepare(items, o)
    assert labels == ("Potential (V vs. RHE)", "Current density (mA cm⁻²)")
    assert o["basis"] == o["area"] == "recorded" and o["shift"] == ""
    assert any("分别换算" in n for n in notes)
    for i, ((metadata, x, y), (_, xx, yy, _)) in enumerate(zip(before, rows, strict=True)):
        np.testing.assert_allclose(xx, x + [0.8, shift][i])
        np.testing.assert_allclose(yy, y * 1000 / [0.5, 2][i])
        assert items[i][0].metadata == metadata
        np.testing.assert_array_equal(items[i][1][1], x)
        np.testing.assert_array_equal(items[i][1][2], y)
    assert [t["shiftV"] for t in o["conditionTransforms"]] == [0.8, shift]
    assert [t["areaCm2"] for t in o["conditionTransforms"]] == [0.5, 2]
    assert analysis_defaults(items)["settings"] == {"basis": "recorded", "area": "recorded"}


def test_one_axis_can_use_original_units_independently():
    items = [curve("a", known()), curve("b", known("0.7", 2))]
    # Display both source potentials unchanged, but still show density.
    o = settings(conditionMode="confirmed", basis="original", area="recorded")
    labels, rows, notes = prepare(items, o)
    assert labels == ("Potential (V, source scales)", "Current density (mA cm⁻²)")
    assert not any(t["shiftV"] is not None for t in o["conditionTransforms"])
    assert any("不能视为同一电位基准" in n for n in notes)
    np.testing.assert_array_equal(rows[1][1], items[1][1][1])
    np.testing.assert_allclose(rows[1][2], items[1][1][2] * 1000 / 2)
    # Independently turn off area normalization, while both potentials stay RHE.
    o = settings(conditionMode="confirmed", basis="recorded", area="")
    labels, rows, _ = prepare(items, o)
    assert labels == ("Potential (V vs. RHE)", "Current (mA)")
    np.testing.assert_allclose(rows[1][1], items[1][1][1] + 0.7)
    np.testing.assert_allclose(rows[1][2], items[1][1][2] * 1000)


def test_missing_area_or_reference_never_filled_with_another_sources_number():
    a = curve("known", known())
    b = curve("no area", {"basis": "rhe"})
    labels, rows, _ = prepare([a, b], settings())
    assert labels == ("Potential (V vs. RHE)", "Current (mA)")
    np.testing.assert_array_equal(rows[1][1], b[1][1])
    b = curve("no ref", {"area": 2})
    labels, rows, _ = prepare([a, b], settings())
    assert labels == ("Potential (V, source scales)", "Current density (mA cm⁻²)")
    np.testing.assert_array_equal(rows[1][1], b[1][1])
    np.testing.assert_allclose(rows[1][2], b[1][2] * 500)
    with pytest.raises(ValueError, match="未确认参比"):
        prepare([a, b], settings(conditionMode="confirmed", basis="recorded", area="recorded"))
    with pytest.raises(ValueError, match="未记录面积"):
        prepare(
            [a, curve("missing", {"basis": "rhe"})],
            settings(conditionMode="confirmed", basis="recorded", area="recorded"),
        )


@pytest.mark.parametrize("kind", ["V", "ZE", "t"])
def test_other_absolute_signal_axes_respect_per_source_transform(kind):
    items = [curve("a", known(), kind), curve("b", known("0.7", 2), kind)]
    labels, rows, _ = prepare(items, settings())
    if kind == "V":
        assert labels[1] == "Potential (V vs. RHE)"
        np.testing.assert_allclose(rows[1][2], items[1][1][2] + 0.7)
        np.testing.assert_array_equal(rows[1][1], items[1][1][1])
    elif kind == "ZE":
        assert labels[0] == "Potential (V vs. RHE)"
        np.testing.assert_allclose(rows[1][1], items[1][1][1] + 0.7)
        np.testing.assert_array_equal(rows[1][2], items[1][1][2])
    else:
        assert labels[1] == "Current density (mA cm⁻²)"
        np.testing.assert_allclose(rows[1][2], items[1][1][2] * 500)
        np.testing.assert_array_equal(rows[1][1], items[1][1][1])


@pytest.mark.parametrize(
    "extra",
    [dict(mode="tafel"), dict(mode="window"), dict(r="20"), dict(recipe=[dict(op="multiply", value=2)])],
)
def test_unsupported_joint_transform_explicitly_rejected(extra):
    with pytest.raises(ValueError, match="分别选择曲线"):
        prepare([curve("a", known()), curve("b", known("0.7", 2))], settings(**extra))


def test_xlsx_raw_source_and_vlt_roundtrip_use_same_visible_values(tmp_path):
    items = [curve("a", known()), curve("b", {"basis": "rhe", "area": 2})]
    o = settings()
    result = prepare(items, o)
    wb = load_workbook(BytesIO(book(result, items, o)), read_only=True)
    try:
        for j, (_, (_, x, y, _)) in enumerate(items, 1):
            raw, derived = wb[f"原始{j}"], wb[f"结果{j}"]
            np.testing.assert_allclose([r[0] for r in raw.iter_rows(min_row=3, values_only=True)], x)
            np.testing.assert_allclose([r[1] for r in raw.iter_rows(min_row=3, values_only=True)], y)
            np.testing.assert_allclose(
                [r[0] for r in derived.iter_rows(min_row=3, values_only=True)], result[1][j - 1][1]
            )
            np.testing.assert_allclose(
                [r[1] for r in derived.iter_rows(min_row=3, values_only=True)], result[1][j - 1][2]
            )
        summary = "".join(str(r) for r in wb["分析记录"].values)
        assert "conditionTransforms" in summary and "areaCm2" in summary and "shiftV" in summary
    finally:
        wb.close()
    run = sessions.Session(items, o, 1, folder=tmp_path)
    run.save_analysis()
    saved, options, status = sessions.load(run.path)
    assert status == "complete"
    # A stale or edited transform cache is not an input source of truth.
    options["conditionTransforms"][0]["shiftV"] = -99
    reopened = prepare(saved, options)
    for (_, x, y, _), (_, xx, yy, _) in zip(result[1], reopened[1], strict=True):
        np.testing.assert_array_equal(x, xx)
        np.testing.assert_array_equal(y, yy)
    assert options["conditionTransforms"][0]["shiftV"] == 0.8


def test_cap_only_combines_same_electrode_area_with_reference_invariance():
    items = []
    x = np.array([-0.1, 0.1, 0.2, 0.1, -0.1])
    for rate, offset in zip((20, 40, 60, 80, 100), (0.8, 0.7, 0.6, 0.5, 0.4), strict=True):
        n = TraceName(str(rate))
        n.technique = "CV"
        n.scan = rate
        n.metadata = {"测量条件": known(offset, 0.5)}
        i = 1e-3 * rate / 1000
        items.append((n, ("E", x + 0.8 - offset, np.array([i, i, 0, -i, -i]), None)))
    result = prepare(items, settings(mode="cap", target=0.84, cs="40"))
    # Same electrode capacitance, independent source reference offsets.
    assert any("1 mF" in note and "ECSA 25 cm²" in note for note in result[2])
    items[-1][0].metadata["测量条件"]["area"] = 2
    with pytest.raises(ValueError, match="面积不同"):
        prepare(items, settings(mode="cap", target=0.84, cs="40"))
    with pytest.raises(ValueError, match="面积不同"):
        prepare(
            items,
            settings(
                mode="cap", target=0.84, cs="40", conditionMode="confirmed", basis="recorded", area=""
            ),
        )


def test_project_reopens_manual_recorded_mode_without_changing_plan(tmp_path):
    from tests.fixtures.projects import state
    from voltlab.workflow import projects

    items = [curve("A", known()), curve("B", known("0.7", 2))]
    s = state(2)
    s["selection"] = [0, 1]
    s["options"]["basis"] = "recorded"
    s["analysisConditions"] = [
        [
            "0,1",
            dict(
                ref=dict(kind="", offset="", ph="", temp=""),
                basis="recorded",
                area="recorded",
                conditionMode="confirmed",
                areaAvailable=True,
                refAvailable=True,
            ),
        ]
    ]
    path = tmp_path / "percurve.vlproj"
    projects.save(path, items, s)
    recovered, restored, _ = projects.load(path)
    assert restored["draft"] == s["draft"]
    assert restored["analysisConditions"] == s["analysisConditions"]
    result = prepare(recovered, dict(restored["analysisConditions"][0][1], paper={"unit": "mA"}))
    assert result[0] == ("Potential (V vs. RHE)", "Current density (mA cm⁻²)")


def test_a_single_shared_adaptive_current_unit_for_normalized_traces():
    a = curve("A", known())
    b = curve("B", known("0.7", 2))
    for item in (a, b):
        item[1][2][:] *= 1e-5
    o = settings(paper={"unit": "auto"})
    labels, rows, _ = prepare([a, b], o)
    assert labels[1] == "Current density (nA cm⁻²)"
    assert o["paper"]["unit"] == "nA"
    np.testing.assert_allclose(rows[0][2], a[1][2] * 1e9 / 0.5)
    np.testing.assert_allclose(rows[1][2], b[1][2] * 1e9 / 2)


def test_current_view_and_svg_export_have_the_same_normalized_coordinates():
    from voltlab.reporting.paper import chart
    from voltlab.reporting.preview import frame

    items = [curve("A", known("-0.2", 0.5)), curve("B", {"basis": "rhe", "area": 2})]
    o = settings(
        paper=dict(
            unit="mA",
            rangeX="Potential (V vs. RHE)",
            rangeY="Current density (mA cm⁻²)",
            xmin="-0.35",
            xmax="-0.12",
            ymin="0",
            ymax="8",
        )
    )
    result = prepare(items, o)
    assert o["conditionTransforms"][0]["shiftV"] == -0.2
    np.testing.assert_allclose(result[1][0][1], items[0][1][1] - 0.2)
    np.testing.assert_array_equal(result[1][1][1], items[1][1][1])
    preview = frame(result, o)
    exported = {}
    svg = chart(result, "svg", o["paper"], geometry=exported)
    assert preview[4] == result[0]
    assert preview[-1]["x"] == exported["x"] == [-0.35, -0.12]
    assert preview[-1]["y"] == exported["y"] == [0, 8]
    assert b"Potential (V vs. RHE)" in svg
    assert "Current density (mA cm⁻²)".encode() in svg
