"""Known Cdl, deliberate off-grid target, scan rates and raw data across exports."""

from io import BytesIO

import numpy as np
import pytest
from matplotlib.figure import Figure
from openpyxl import load_workbook

from voltlab.data import TraceName
from voltlab.reporting.paper import chart
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare


def capacitive_curves():
    items = []
    # Unsorted scans, a modest background and nonzero intercept; linear
    # interpolation of each direction gives analytical ΔI/2 exactly at target.
    rates = [50, 10, 100, 20]
    potential = np.r_[np.linspace(-0.2, 0.3, 11), np.linspace(0.25, -0.2, 10)]
    for rate in rates:
        name = TraceName(f"cv_{rate}.csv")
        name.technique = "CV"
        name.scan = rate
        background = 6e-6 + 1.2e-6 * potential
        delta = 1.6e-3 * rate / 1000 + 2e-6
        current = background + np.r_[np.full(10, delta), 0, np.full(10, -delta)]
        items.append((name, ("E", potential.copy(), current, None)))
    return items, rates


@pytest.mark.parametrize("area", ["", "0.4"])
def test_cdl_current_or_density_with_known_total_ecsa(area, monkeypatch):
    items, rates = capacitive_curves()
    options = dict(mode="cap", basis="original", target="0.037", area=area, cs="40")
    result = prepare(items, options)
    labels, rows, notes = result
    scale = float(area or 1)
    expected = (np.array(rates) * 1.6e-3 + 2e-3) / scale
    np.testing.assert_allclose(rows[0][1], rates)
    np.testing.assert_allclose(rows[0][2], expected)
    assert "Cdl 1.6 mF" in notes[0] and "ECSA 40 cm²" in notes[0]
    assert "R² 1.00000" in notes[0]
    assert "Cdl/area 4 mF/cm²" in notes[0] if area else "Cdl/area" not in notes[0]
    assert labels == (
        "Scan rate (mV/s)",
        "Δj / 2 (mA cm⁻²)" if area else "ΔI / 2 (mA)",
    )
    # Inspect actual matplotlib artists at saving, not merely the data label.
    saved = []
    original = Figure.savefig

    def capture(figure, *args, **kwargs):
        saved.extend(figure.axes[0].get_lines())
        return original(figure, *args, **kwargs)

    monkeypatch.setattr(Figure, "savefig", capture)
    svg = chart(result, "svg", options["paper"])
    assert labels[1].encode() in svg
    assert len(saved) == 2
    assert saved[0].get_marker() == "o"
    assert saved[0].get_linestyle() == "None"
    assert saved[1].get_linestyle() == "-"
    np.testing.assert_allclose(saved[1].get_xdata(), [10, 100])
    np.testing.assert_allclose(saved[1].get_ydata(), (np.array([10, 100]) * 1.6e-3 + 2e-3) / scale)

    workbook = load_workbook(BytesIO(book(result, items, options)), read_only=True, data_only=True)
    try:
        sheet = workbook["结果1"]
        assert sheet["B2"].value == labels[1]
        np.testing.assert_allclose([row[1] for row in list(sheet.values)[2:]], expected)
        for i, (_, (_, x, y, _)) in enumerate(items, 1):
            sheet = workbook[f"原始{i}"]
            np.testing.assert_allclose(list(sheet.values)[2:], np.column_stack((x, y)))
    finally:
        workbook.close()


def test_cdl_without_specific_capacitance_has_no_ecsa_claim():
    items, _ = capacitive_curves()
    _, _, notes = prepare(items, dict(mode="cap", target="0.037", area="0.4"))
    assert "Cdl 1.6 mF" in notes[0]
    assert "Cdl/area 4 mF/cm²" in notes[0]
    assert "ECSA" not in notes[0]
