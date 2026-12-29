"""Voltage noise presentation preserves V in source columns and potential references."""

from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.data import TraceName, noise
from voltlab.data.units import display_gain
from voltlab.reporting import appearance, panels
from voltlab.reporting.paper import chart
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare


def signal(factor):
    name = TraceName("电压")
    name.technique = "ECN"
    return (name, ("U", np.arange(5, dtype=float), np.array([0, 2, -3, 6, -1]) * factor, None))


@pytest.mark.parametrize("factor,unit", [(1, "V"), (0.001, "mV"), (1e-6, "µV"), (1e-9, "nV")])
def test_scale(factor, unit):
    t = signal(factor)
    cfg = dict(mode="window", fromX="1", toX="3", paper={})
    labels, rows, _ = prepare([t], cfg)
    assert labels == ("Time (s)", f"Voltage ({unit})")
    assert display_gain("U", cfg["paper"]) == pytest.approx(1 / factor)
    assert rows.metrics[0][1]["最大 / " + unit] == pytest.approx(6)
    assert max(rows[0][2]) == pytest.approx(6)
    assert max(t[1][2]) == pytest.approx(6 * factor)
    assert prepare([t], dict(paper=dict(voltageUnit="V")))[0][1] == "Voltage (V)"
    assert prepare([t], dict(paper=dict(ystep="0.00001")))[0][1] == "Voltage (V)"


def test_default_potential_and_shared_panels():
    a = signal(1e-6)
    b = signal(0.001)
    rows = panels.panel_data(dict(share="both", entries=[dict(id=0), dict(id=1)]), [a, b], prepare)
    assert rows[0].data[0][1] == rows[1].data[0][1] == "Voltage (mV)"
    assert rows[0].bounds == rows[1].bounds
    ref = [("ref", ("V", *a[1][1:]))]
    result = prepare(ref, dict(mode="raw", shift="0.01", paper=dict(voltageUnit="nV")))
    assert result[0][1] == "Potential (V vs. RHE)"
    np.testing.assert_allclose(result[1][0][2], a[1][2] + 0.01)
    with pytest.raises(ValueError):
        appearance.preferences(dict(voltageUnit="mA"))


def test_export_result_and_original_units():
    u = signal(0.001)
    n = TraceName("电流")
    n.technique = "ECN"
    items = noise.pair([(n, ("t", u[1][1], u[1][2] / 5000, None)), u])[1:]
    cfg = dict(mode="raw", paper={})
    result = prepare(items, cfg)
    svg = chart(result, "svg", cfg["paper"])
    assert b"Voltage (mV)" in svg
    assert chart(result, "pdf", cfg["paper"]).startswith(b"%PDF")
    wb = load_workbook(BytesIO(book(result, items, cfg)), read_only=True, data_only=True)
    rows = list(wb["ECN 噪声统计"].values)
    assert dict((row[0], row[1]) for row in rows)["噪声电阻 Rₙ / Ω"] == pytest.approx(5000)
    assert wb["结果1"]["B2"].value == "Voltage (mV)"
    assert wb["原始1"]["B2"].value == "U/V"
    assert wb["结果1"]["B4"].value == pytest.approx(2)
    assert wb["原始1"]["B4"].value == pytest.approx(0.002)
    wb.close()
