import io
import json

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.analysis.corrosion import Tafel, calculate, millivolt, segments
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare


def sweep(center=0.03, rate=8, step=0.001, reverse=False):
    x = np.arange(-300, 300) * step
    if reverse:
        x = x[::-1]
    y = (10 ** ((x - center) * rate) - 10 ** ((center - x) * rate)) * 1.0e-7
    return x, y


def data():
    x, y = sweep()
    return [("sample", ("E", x, y, None))]


def test_boundaries():
    assert segments([1, 2, 3, 4, 3, 2, 1, 2]) == [(0, 3), (3, 6), (6, 8)]
    for w in (0.3028, -0.3028):
        assert millivolt(w) == pytest.approx(np.copysign(0.302, w))


@pytest.mark.parametrize("rev", [True, False])
@pytest.mark.parametrize("span", [0.04, 0.06, 0.1])
@pytest.mark.parametrize("legacy", [True, False])
def test_kinetics(rev, span, legacy):
    x, y = sweep(reverse=rev)
    t = Tafel(x, y, legacy=legacy)
    d = t.solve(span)
    assert d["eq"] == pytest.approx(0.03)
    assert d["rp"] == pytest.approx(1 / (16 * 1e-7 * np.log(10)), rel=0.01)
    assert d["icorr"] == pytest.approx(1e-7, rel=0.12)
    assert d["cross"] == pytest.approx(0.03, abs=0.001)
    assert d["ma"] > 0 > d["mc"]
    assert not d["flags"]


@pytest.mark.parametrize("options", [{"anode": (0.08, 0.15)}, {"cathode": (-0.12, -0.04)}, {}])
def test_fit_windows(options):
    e, j = sweep()
    t = Tafel(e, j * (1 + 0.01 * np.sin(e * 44)))
    d = t.solve(fit=True, **options)
    assert len(t.steps) >= 3
    if "anode" in options:
        assert d["al"] == pytest.approx(0.08)
    if "cathode" in options:
        assert d["cl"] == pytest.approx(-0.12)


def test_two_segments_and_rates():
    x, y = sweep()
    a, b = sweep(0.04, reverse=True)
    items = [("a", ("E", np.r_[x, a + 0.001], np.r_[y, b], None))]
    options = dict(
        mode="corrosion",
        basis="raw",
        ref={"kind": "total", "offset": ".46"},
        area="1",
        corrSegment="2",
        corrRates="yes",
        density="7.86",
        electronCount="2",
        molarMass="55.845",
    )
    result = prepare(items, options)
    labels, rows, _ = result
    assert "RHE" in labels[0]
    d = rows.corrosion[0]
    assert d["eq"] + d["shift"] == pytest.approx(0.501)
    assert d["mm"] == pytest.approx(d["mil"] * 0.0254)
    assert d["gram"] * 8760 == pytest.approx(d["mm"] * 7.86 / 10)
    assert d["jcorr"] == d["icorr"]
    actual = frame(result, options)
    json.dumps(actual, allow_nan=False)
    assert "corrosion" in actual[-1]
    wb = load_workbook(io.BytesIO(book(result, items, options)), read_only=True)
    assert "腐蚀分析" in wb.sheetnames
    assert "原始1" in wb.sheetnames
    assert any(row[1] == "Icorr / A" and row[2] > 0 for row in wb["腐蚀分析"].values)
    wb.close()


def test_manual_rhe_windows():
    d = calculate(data(), dict(corrEq=".53", corrALow=".61", corrAHigh=".66", shift=".5"))[1].corrosion[0]
    assert d["eq"] == pytest.approx(0.03)
    assert d["al"] == pytest.approx(0.11)
    assert d["ah"] == pytest.approx(0.16)


def test_one_side():
    t = Tafel(*sweep(0.26))
    d = t.solve()
    assert d["a"] is None
    assert "rp" not in d and d["flags"]
    with pytest.raises(ValueError, match="Fit"):
        t.solve(fit=True)


@pytest.mark.parametrize(
    "o",
    [
        {"corrSegment": "3"},
        {"corrSegment": "1.2"},
        {"corrStyle": "fit", "corrEq": ".01"},
        {"corrALow": ".2"},
        {"corrALow": "-.1", "corrAHigh": ".2"},
        {"corrWidth": "0"},
        {"corrRates": "yes"},
        {"corrRates": "yes", "area": "1", "density": "a"},
    ],
)
def test_errors(o):
    with pytest.raises(ValueError):
        calculate(data(), o)


def test_no_crossing():
    e, j = sweep()
    with pytest.raises(ValueError, match="没有过零"):
        Tafel(e, abs(j) + 1e-11).solve()
    with pytest.raises(ValueError):
        Tafel(np.r_[e, e[::-1]], np.r_[j, j[::-1]])
