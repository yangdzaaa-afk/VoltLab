import io
import json

import numpy as np
import pytest
from openpyxl import load_workbook
from scipy.signal import savgol_filter

from voltlab.analysis.processing import derive
from voltlab.analysis.signals import integral, interpolate, local, semi, spectrum
from voltlab.desktop.app import Api
from voltlab.formats.dataio import TraceName
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


@pytest.mark.parametrize("points", [7, 11, 23, 49])
@pytest.mark.parametrize("order", [0, 1, 2, 3, 4, 5])
def test_polynomial_and_derivatives(points, order):
    y = np.random.default_rng(91).normal(size=110)
    exact = savgol_filter(y, points, max(2, order), deriv=order, mode="interp")
    actual = local(y, points, order)
    np.testing.assert_allclose(exact, actual, atol=max(abs(exact)) * 1e-5, rtol=1e-5)


def curve(k="t", title="trace"):
    x = np.linspace(0, 1, 101)
    name = TraceName(title)
    if k == "E":
        name.technique = "LSV"
        name.scan = 500
    return name, (k, x, 0.1 * x + 0.3, None)


def test_integral_and_half():
    a = np.ones(10)
    np.testing.assert_allclose(integral(a, 0.05), np.arange(10) * 0.05, atol=2e-7)
    np.testing.assert_allclose(semi(a, 0.04)[:4], [0.2, 0.3, 0.375, 0.4375], atol=1e-7)
    np.testing.assert_allclose(semi(a, 0.04, True), 0.0, atol=1e-5)
    # Two consecutive half integrals equal the left-inclusive running sum.
    x = np.sin(np.arange(6000) * 0.01)
    np.testing.assert_allclose(semi(semi(x, 0.25), 0.25), np.cumsum(x) * 0.25, atol=2e-5)


def test_frequency_scale():
    t = np.arange(1024) / 1024
    v = 0.002 * np.cos(2 * np.pi * 64 * t)
    item = ("signal", ("t", t, v, None))
    _, rows, _ = prepare([item], dict(mode="transform", transform="fft", paper={"unit": "A"}))
    _, x, y, _ = rows[0]
    assert len(y) == 513 and x[np.argmax(y)] == 64
    assert max(y) == pytest.approx(0.001)
    assert max(spectrum(v)) == pytest.approx(0.001)
    np.testing.assert_array_equal(interpolate(v, 4)[::4], v)


def test_derived_recipe_reversible():
    raw = [curve()]
    x, y = raw[0][1][1:3]
    original = y.copy()
    o = dict(
        recipe=[
            dict(op="multiply", value=5),
            dict(op="replace", index=4, value=9),
            dict(op="snip", start=1, end=2),
        ]
    )
    _, a, b, _ = derive(raw, o)[0][1]
    assert len(a) == 98 and a[0] == 0.01 and b[2] == 9 and b[0] == y[1] * 5
    np.testing.assert_array_equal(y, original)
    wb = load_workbook(io.BytesIO(book(prepare(raw, o), raw, o)))
    assert len(list(wb["处理步骤"].values)) == 4 and wb["原始1"]["B6"].value == pytest.approx(original[3])
    assert wb["结果1"]["B5"].value == 9000


def test_baseline_rhe_region_before_ir():
    x = np.linspace(-0.4, 0.6, 101)
    peak = np.maximum(0, 1 - abs(x - 0.1) / 0.1)
    y = 0.1 * x * x + 0.2 * x + 0.4 + peak
    data = [("peak", ("E", x, y, None))]
    o = dict(
        recipe=[dict(op="baseline", ignore=".59:.81", degree=2)],
        basis="raw",
        ref=dict(kind="total", offset=0.6),
        paper={"unit": "A"},
    )
    _, vx, vy, _ = prepare(data, o)[1][0]
    np.testing.assert_allclose(vx, x + 0.6)
    np.testing.assert_allclose(vy, peak, atol=1e-12)
    x, y = curve()[1][1:3]
    a = derive([curve()], dict(recipe=[dict(op="line", left=0, right=1)]))
    np.testing.assert_allclose(a[0][1][2], 0, atol=1e-12)


def test_average_grid_and_blank():
    n, (k, x, y, f) = curve("E")
    data = [(n, (k, x, y, f)), (n, (k, x, y * 0.25, f))]
    for op, scale in [("mean", 0.625), ("subtract", 0.75)]:
        name, (_, _, v, _) = derive(data, dict(recipe=[dict(op=op)]))[0]
        assert name.scan == n.scan
        np.testing.assert_allclose(v, scale * y)
    data[-1] = (n, (k, x + 0.001, y, None))
    with pytest.raises(ValueError, match="网格"):
        derive(data, dict(recipe=[dict(op="subtract")]))
    data[-1] = curve("E")
    data[-1][0].scan = 1
    with pytest.raises(ValueError, match="扫速"):
        derive(data, dict(recipe=[dict(op="mean")]))


def test_integral_path_and_signed():
    n, (_, x, y, f) = curve("E")
    items = [(n, ("E", x[::-1], y[::-1], f))]
    for sign, direction in [(1, "path"), (-1, "signed")]:
        for operation, target in [("derivative", -0.1), ("integral", 0.35)]:
            o = dict(mode="transform", orientation=direction, transform=operation, paper={"unit": "A"})
            result = prepare(items, o)
            assert result[1][0][2][-1] == pytest.approx(sign * target, abs=1e-5)
            json.dumps(frame(result, o), allow_nan=False)


def test_processing_not_crossing_segments():
    x = np.r_[np.arange(20), np.arange(20, 0, -1)]
    y = np.r_[np.ones(20), np.zeros(20)]
    a = [("loop", ("E", x, y, None))]
    out = derive(a, dict(recipe=[dict(op="smooth", points=9)]))
    np.testing.assert_allclose(out[0][1][2], y, atol=1e-6)
    out = derive(a, dict(recipe=[dict(op="segment", index=2)]))
    np.testing.assert_array_equal(out[0][1][1], x[20:])


def test_restore_processing(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    api._add([curve("E")])
    req = {"ids": [0], "o": dict(mode="transform", transform="fft", recipe=[dict(op="smooth", points=7)])}
    before = api._dispatch("preview", req)
    key = api._dispatch("snapshot", req)
    api._dispatch("clear", None)
    (_, ids), o, state = api._dispatch("restore", key)
    after = api._dispatch("preview", dict(ids=ids, o=o))
    assert state == "complete" and before[1:] == after[1:] and o["recipe"] == req["o"]["recipe"]
    np.testing.assert_array_equal(api._items[0][1][2], curve("E")[1][2])


@pytest.mark.parametrize(
    "op",
    [
        dict(op="smooth", points=0),
        dict(op="smooth", points=8),
        dict(op="mean"),
        dict(op="line", left=1, right=1),
        dict(op="baseline", ignore="0:1"),
        dict(op="replace", index=0, value=1),
        dict(op="interpolate", scale=3),
        dict(op="snip", start=100),
        dict(op="lowpass", cutoff=100),
    ],
)
def test_guardrails(op):
    with pytest.raises(ValueError, match="第 1 步"):
        derive([curve()], dict(recipe=[op]))
