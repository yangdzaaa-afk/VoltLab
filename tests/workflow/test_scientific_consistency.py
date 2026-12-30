"""Offline scientific workflow audit: no inferred RHE, no cross-reference arithmetic."""

import re
from copy import deepcopy
from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.analysis.test_measure import sweep
from voltlab.data import TraceName
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def peak_series(offsets=None):
    items = []
    for i, (rate, displacement) in enumerate(zip((10, 20, 40), (-0.01, 0, 0.01), strict=True)):
        name, (kind, x, y, f) = sweep(rate=rate)
        name = TraceName(f"scan-{rate}")
        name.technique, name.scan = "CV", rate
        if offsets is not None and offsets[i] is not None:
            name.metadata = {
                "测量条件": dict(basis="raw", ref=dict(kind="total", offset=offsets[i]), area=0.5)
            }
        items.append((name, (kind, x + displacement, y, f)))
    return items


def peak_options(**kwargs):
    return {
        "mode": "window",
        "relationship": "log",
        "basis": "original",
        "fromX": 0.1,
        "toX": 0.3,
        "paper": {"unit": "mA"},
        **kwargs,
    }


@pytest.mark.parametrize(
    ("basis", "source_rhe"), [("original", False), ("raw", False), ("rhe", True), ("original", True)]
)
def test_peak_log_fit_actual_scale_matches_preview_workbook_and_record(tmp_path, basis, source_rhe):
    # A shared original reference is known for these three scans. The same
    # physical peaks are compared before and after an explicit 0.2 V shift.
    if source_rhe:
        items = peak_series()
        for name, _ in items:
            name.metadata = {"测量条件": dict(basis="rhe", area=0.5)}
        offset = 0
    else:
        items = peak_series([0.2] * 3)
        offset = 0.2 if basis == "raw" else 0
    expected_potential = np.array([0.19, 0.20, 0.21]) + offset
    expected_label = (
        "Peak potential (V, raw ref)"
        if basis == "original" and not source_rhe
        else "Peak potential (V vs. RHE)"
    )
    options = peak_options(
        conditionMode="confirmed",
        area="0.5",
        basis=basis,
        ref=dict(kind="total", offset=0.2),
        fromX=0.1 + offset,
        toX=0.3 + offset,
    )
    original = deepcopy(items)
    result = prepare(items, options)
    assert options["basis"] == basis
    assert result[0][1] == expected_label
    np.testing.assert_allclose(result[1][0][2], expected_potential)
    assert result[1].fit == pytest.approx((0.01 / np.log10(2), 0.19 - 0.01 / np.log10(2) + offset, 1))
    plotted = frame(result, options)
    assert plotted[-2][1] == expected_label
    wb = load_workbook(BytesIO(book(result, items, options)), read_only=True, data_only=True)
    try:
        data = list(wb["结果1"].values)
        assert data[1][1] == expected_label
        np.testing.assert_allclose([r[1] for r in data[2:]], expected_potential)
        # Raw input is unaffected by the selected reference, graph or fit.
        for i, (_, (k, x, y, f)) in enumerate(original, 1):
            raw = list(wb[f"原始{i}"].values)[2:]
            np.testing.assert_allclose(np.asarray(raw)[:, :2], np.c_[x, y])
    finally:
        wb.close()
    record = sessions.Session(items, options, 1, folder=tmp_path)
    record.save_analysis()
    saved, loaded, status = sessions.load(record.path)
    assert status == "complete"
    repeated = prepare(saved, loaded)
    assert repeated[0] == result[0]
    np.testing.assert_array_equal(repeated[1][0][2], result[1][0][2])
    for (name, (_, x, y, _)), (source, (_, old_x, old_y, _)) in zip(saved, original, strict=True):
        assert name.metadata == source.metadata
        np.testing.assert_array_equal(x, old_x)
        np.testing.assert_array_equal(y, old_y)


@pytest.mark.parametrize("originals", [[0.2, 0.5, 0.2], [0.2, None, 0.2], None])
def test_peak_potential_regression_rejects_unknown_or_mixed_original_reference(originals):
    items = peak_series(originals)
    for condition in ("recorded", "confirmed", "saved"):
        # Known unequal references under automatic recorded mode already
        # require per-source transforms, which only support raw/Cdl views.
        with pytest.raises(ValueError, match="电位基准不能确认一致|按各记录换算"):
            prepare(items, peak_options(conditionMode=condition, area=""))
    # A legacy caller supplying explicit analysis options is still supported,
    # but its unconverted ordinate must never claim RHE.
    if originals is None:
        result = prepare(items, peak_options())
        assert result[0][1] == "Peak potential (V, raw ref)"
    # Unrelated per-curve display is still available for unknown references.
    assert len(prepare(items, dict(mode="raw", conditionMode="recorded"))[1]) == 3


def test_confirmed_common_shift_can_enable_unknown_source_peak_fit():
    result = prepare(
        peak_series(),
        peak_options(
            conditionMode="confirmed",
            basis="raw",
            area="0.5",
            ref={"kind": "total", "offset": 0.2},
            fromX=0.3,
            toX=0.5,
        ),
    )
    assert result[0][1] == "Peak potential (V vs. RHE)"
    np.testing.assert_allclose(result[1][0][2], [0.39, 0.40, 0.41])
    assert any("未被补写" in n for n in result[2])


@pytest.mark.parametrize("op, expected", [("mean", [2, 3, 4]), ("subtract", [-2, -2, -2])])
@pytest.mark.parametrize("kind", ["E", "V", "ZE"])
def test_math_combines_only_comparable_original_potential_scales(op, expected, kind):
    items = []
    for i, offset in enumerate((0.2, 0.5)):
        n = TraceName(f"curve-{i}")
        n.technique = {"V": "CP", "ZE": "IMPE", "E": "LSV"}[kind]
        n.metadata = {"测量条件": dict(basis="raw", ref=dict(kind="total", offset=offset))}
        items.append((n, (kind, np.array([0.1, 0.2, 0.3]), np.array([1, 2, 3], float) + 2 * i, None)))
    o = dict(
        mode="raw", basis="original", conditionMode="confirmed", recipe=[dict(op=op)], paper={"unit": "A"}
    )
    with pytest.raises(ValueError, match="电位基准不能确认一致"):
        prepare(items, deepcopy(o))
    # The operator chooses the original scale; identical recorded offsets
    # are sufficient evidence of a common scale. No correction is applied.
    items[1][0].metadata["测量条件"]["ref"]["offset"] = 0.2
    result = prepare(items, deepcopy(o))
    np.testing.assert_allclose(result[1][0][1], items[0][1][1])
    np.testing.assert_allclose(result[1][0][2], expected)
    for name, _ in items:
        name.metadata["测量条件"] = {"basis": "rhe"}
    result = prepare(items, deepcopy(o))
    assert "Potential (V vs. RHE)" in result[0]
    np.testing.assert_allclose(result[1][0][1], items[0][1][1])
    np.testing.assert_allclose(result[1][0][2], expected)


@pytest.mark.parametrize(
    "kind,paper,area,expected_unit,values",
    [
        ("t", {"unit": "µA"}, "", "µA", [1.00000001, 1.00000002]),
        ("E", {"unit": "µA"}, "0.5", "µA/cm²", [2.00000002, 2.00000004]),
        ("U", {"voltageUnit": "µV"}, "", "µV", [1.00000001, 1.00000002]),
        ("C", {"chargeUnit": "µC"}, "", "µC", [1.00000001, 1.00000002]),
    ],
)
def test_narrow_extrema_notes_follow_display_units_and_keep_distinct_values(
    kind, paper, area, expected_unit, values
):
    n = TraceName("steady")
    n.technique = {"t": "i-t", "E": "LSV", "U": "ECN", "C": "CC"}[kind]
    raw = np.array([1.00000001e-6, 1.00000002e-6])
    item = (n, (kind, np.array([0.0, 1.0]), raw, None))
    o = dict(mode="raw", area=area, paper=paper)
    result = prepare([item], o)
    np.testing.assert_allclose(result[1][0][2], values, rtol=1e-12)
    found = re.search(r"最小 ([^ ]+) / 最大 ([^ ]+) ([^ ·]+)", result[2][0])
    assert found and found.group(3) == expected_unit
    a, b = map(float, found.groups()[:2])
    assert a != b
    np.testing.assert_allclose([a, b], values, rtol=1e-8)
    np.testing.assert_array_equal(item[1][2], [1.00000001e-6, 1.00000002e-6])
    view = frame(result, o)
    assert view[1] == result[2]
    wb = load_workbook(BytesIO(book(result, [item], o)), read_only=True, data_only=True)
    try:
        assert any(result[2][0] in row for row in wb["分析记录"].values)
        np.testing.assert_allclose([row[1] for row in list(wb["结果1"].values)[2:]], values, rtol=1e-12)
        np.testing.assert_allclose([row[1] for row in list(wb["原始1"].values)[2:]], raw, rtol=1e-12)
    finally:
        wb.close()
