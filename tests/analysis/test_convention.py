import numpy as np
import pytest
from voltlab.workflow.pipeline import prepare
from voltlab.formats.dataio import TraceName
from tests.analysis.test_measure import sweep
from tests.analysis.test_autopeak import demo


@pytest.mark.parametrize(
    "unit,scale", [("pA", 1e12), ("nA", 1e9), ("µA", 1e6), ("mA", 1e3), ("A", 1.0), ("auto", 1e6)]
)
def test_density_peak_and_area(unit, scale):
    options = dict(mode="autopeak", peakShape="gaussian", area=".2", paper=dict(unit=unit))
    labels, rows, _ = prepare([demo()], options)
    value = rows.metrics[0][1]
    suffix = "µA" if unit == "auto" else unit
    assert labels[1] == "Current density (" + suffix + " cm⁻²)"
    assert value["净峰高 / " + suffix + " cm⁻²"] == pytest.approx(value["ip / A"] * scale / 0.2)
    assert value["电量 / C"] == pytest.approx(value["面积 / (V A)"] * 10)
    _, trace, _ = prepare(
        [sweep(current=1.0e-6)], dict(mode="window", area=0.5, paper=dict(unit=unit), fromX=0.1, toX=0.3)
    )
    assert trace.metrics[0][1]["有符号净电量 / C"] == pytest.approx(1.0e-6)
    time = ("test", ("t", np.array([0.0, 1.0, 3.0]), np.array([1.0, 2.0, 3.0]) * 1.0e-8, None))
    _, interval, _ = prepare([time], dict(mode="window", area=3, paper=dict(unit=unit), fromX=0, toX=3))
    assert interval.metrics[0][1]["区间电量 / C"] == pytest.approx(6.5e-8, abs=1e-15)


def test_density_auto_unit_for_small_signal():
    label, rows, notes = prepare([demo()], dict(mode="raw", area=1, paper=dict(unit="auto")))
    assert label[1] == "Current density (µA cm⁻²)"
    assert min(rows[0][2]) == pytest.approx(-10)
    assert "µA/cm²" in notes[0]


@pytest.mark.parametrize("key,direction", [("anodic", -1), ("cathodic", 1)])
def test_ir_polarity_reverse_does_not_flip_potential(key, direction):
    n, (k, x, y, f) = sweep()
    o = dict(mode="raw", area=".1", r="8", currentSign=key, shift=0.3)
    for recipe in [[], [dict(op="reverse")], [dict(op="multiply", value=-1)]]:
        _, rows, _ = prepare([(n, (k, x, y, f))], dict(o, recipe=recipe))
        np.testing.assert_allclose(rows[0][1], x + 0.3 + direction * 8 * y)


def test_unknown_polarity():
    with pytest.raises(ValueError, match="正号"):
        prepare([demo()], dict(r=10, currentSign="record"))
    n, d = demo()
    n.metadata = {"电流方向": "还原为正"}
    _, rows, _ = prepare([(n, d)], dict(r=10, currentSign="record"))
    np.testing.assert_allclose(rows[0][1], d[1] + 10 * d[2])
    _, legacy, _ = prepare([(n, d)], dict(r=10))
    np.testing.assert_allclose(legacy[0][1], d[1] - 10 * d[2])


def test_anodic_peaks():
    n, (k, x, y, f) = demo()
    out = prepare([(n, (k, x, -y, f))], dict(mode="autopeak", peakShape="gaussian", currentSign="anodic"))
    q = out[1].metrics[0][1]
    assert q["找峰方向"] == "向上"
    assert q["ip / A"] > 0
    out = prepare(
        [demo()],
        dict(mode="autopeak", peakShape="gaussian", currentSign="cathodic", recipe=[{"op": "reverse"}]),
    )
    assert out[1].metrics[0][1]["找峰方向"] == "向上"
