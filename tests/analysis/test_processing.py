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


@pytest.mark.parametrize("op", ["mean", "subtract"])
@pytest.mark.parametrize("sign", [-1, 1])
def test_chi_index_match_respects_sections_and_includes_exactly_two_steps(op, sign):
    x = sign * np.arange(8) / 16
    xx = x + 0.125
    y = np.sin(x)
    yy = np.cos(x)
    a, b = TraceName("trace"), TraceName("blank")
    items = [(a, ("E", x, y, None)), (b, ("E", xx, yy, None))]
    o = {"recipe": [dict(op=op, grid="chi", blank=2)]}
    ((_, (_, abscissa, out, _)),) = derive(items, o)
    np.testing.assert_array_equal(abscissa, x if op == "mean" else xx)
    p, q = y.astype("f"), yy.astype("f")
    np.testing.assert_array_equal(out, (p + q) / 2 if op == "mean" else p - q)
    np.testing.assert_array_equal(y, np.sin(x))
    with pytest.raises(ValueError, match="网格"):
        derive(items, {"recipe": [dict(op=op)]})
    xx[3] += 0.001
    with pytest.raises(ValueError, match="两倍"):
        derive(items, o)
    xx[3] = xx[2]
    with pytest.raises(ValueError, match="方向"):
        derive(items, o)
    xx[:] = x
    b.gap_indices = np.array([3])
    with pytest.raises(ValueError, match="中断"):
        derive(items, o)


def test_chi_blank_has_one_grid_for_every_output():
    x = np.arange(10) / 16
    items = [(str(i), ("E", x + i / 16, x * 3 + i, None)) for i in (0, -2, 2)]
    rows = derive(items, {"recipe": [dict(op="subtract", grid="chi", blank=1)]})
    for (_, (_, xx, yy, _)), i in zip(rows, (-2, 2), strict=True):
        np.testing.assert_array_equal(xx, x)
        np.testing.assert_array_equal(yy, np.full(10, i))
    # The sample first step (not the larger blank step) sets the tolerance.
    larger = x.copy()
    larger[0] -= 1 / 16
    items[0] = (items[0][0], ("E", larger, x, None))
    with pytest.raises(ValueError, match="两倍"):
        derive(items, {"recipe": [dict(op="subtract", grid="chi", blank=1)]})


@pytest.mark.parametrize("component", ["abs", "real", "imag"])
def test_chi_fft_full_and_log_do_not_apply_display_units(component):
    x = np.arange(11) / 8
    y = np.random.default_rng(8042).normal(size=len(x)) * 1e-4
    original = y.copy()
    curves = [("test", ("t", x, y, None))]
    o = dict(mode="transform", transform="fft", component=component, area="0.5")
    ft = np.fft.fft(y, n=16) / 16
    expected = {"abs": abs(ft), "real": ft.real, "imag": ft.imag}[component]
    labels, rows, notes = prepare(curves, dict(o, spectrumView="full"))
    assert labels[0] == "Frequency / Hz" and labels[1].endswith(" (A)")
    assert len(notes) == 1 and "负频率" in notes[0] and "补零" in notes[0]
    np.testing.assert_array_equal(rows[0][1], np.arange(16) / 2)
    np.testing.assert_allclose(rows[0][2], expected, atol=5e-12)
    labels, rows, notes = prepare(curves, dict(o, spectrumView="log", spectrumAxis="index"))
    assert labels[1].startswith("log") and "−38" in notes[0]
    np.testing.assert_array_equal(rows[0][1], np.arange(16))
    np.testing.assert_allclose(rows[0][2], np.log10(np.maximum(expected, 1e-38)), atol=2e-6)
    old = prepare(curves, o)
    assert len(old[1][0][1]) == 9
    np.testing.assert_allclose(old[1][0][2], expected[:9] * 2000, atol=1e-14)
    np.testing.assert_array_equal(original, curves[0][1][2])


def test_scv_spectrum_uses_nominal_period_not_sampling_window():
    n = TraceName("stairs")
    n.technique = "SCV"
    n.metadata = {"阶梯周期 / s": 0.25, "扫描步长 / mV": 2, "采样窗 / s": 0.01}
    x = -np.arange(16) * 0.002
    items = [(n, ("E", x, np.sin(2 * np.pi * np.arange(16) / 4), None))]
    opts = dict(mode="transform", transform="fft", spectrumView="full")
    _, rows, notes = prepare(items, opts)
    np.testing.assert_allclose(rows[0][1], np.arange(16) * 0.25)
    assert np.argmax(rows[0][2][:8]) == 4 and "阶梯周期" in notes[0]
    dense = prepare(items, dict(opts, recipe=[dict(op="resample", count=31)]))
    np.testing.assert_allclose(dense[1][0][1], np.arange(32) * 0.25)
    blank = TraceName("blank")
    blank.technique = "SCV"
    blank.metadata = n.metadata.copy()
    pair = [*items, (blank, ("E", x + 0.002, np.zeros(len(x)), None))]
    recipe = dict(opts, recipe=[dict(op="subtract", grid="chi", blank=2)])
    _, corrected, _ = prepare(pair, recipe)
    np.testing.assert_allclose(corrected[0][1], rows[0][1])
    blank.metadata["阶梯周期 / s"] = 0.5
    with pytest.raises(ValueError, match="阶梯周期或步长不同"):
        prepare(pair, recipe)
    del n.metadata["阶梯周期 / s"]
    with pytest.raises(ValueError, match="阶梯周期"):
        prepare(items, dict(opts, scan=10))
    native = prepare(items, dict(opts, spectrumAxis="native"))
    np.testing.assert_allclose(native[1][0][1], np.arange(16) / 0.032)


def test_chi_log_floor_and_arithmetic_boundary_values():
    x = np.arange(8) / 8
    y = np.array([-2e10, -71.0, -10.0, 0.0, 0.01, 1.0, 65.0, 2e10])
    items = [("trace", ("E", x, y, None))]
    opts = dict(mode="transform", transform="math", area="2", shift=".5", paper={"unit": "mA"})
    for op in ("sqrt", "log10", "reciprocal"):
        with pytest.raises(ValueError, match="定义域"):
            prepare(items, dict(opts, mathOp=op))
    check = {
        "chiLog10": np.log10(np.where(y == 0, 1e-20, abs(y))),
        "chiSqrt": np.sqrt(abs(y)),
        "chiSquare": np.minimum(y, 1e10) ** 2,
        "chiExp": np.exp(np.clip(y, -50, 50)),
        "chiReciprocal": 1 / np.where(y == 0, 1e-20, y),
    }
    for op, expected in check.items():
        _, rows, notes = prepare(items, dict(opts, mathOp=op))
        np.testing.assert_array_equal(rows[0][1], x)
        np.testing.assert_allclose(rows[0][2], expected, rtol=2e-7)
        assert "原厂" in notes[0]
    _, rows, _ = prepare(items, dict(opts, mathOp="chiSquare", mathAxis="x"))
    np.testing.assert_array_equal(rows[0][1], x**2)
    np.testing.assert_array_equal(rows[0][2], y)
    curves = [("zero", ("t", x, np.r_[-1.0, np.zeros(7)], None))]
    opts = dict(mode="transform", transform="fft", spectrumView="log")
    for component in ("real", "imag"):
        assert np.all(prepare(curves, dict(opts, component=component))[1][0][2] == -38)
    with pytest.raises(ValueError, match="单边"):
        prepare(curves, dict(opts, spectrumView="unknown"))


def test_chi_recipe_and_fft_restore_with_unmodified_operands(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    x = np.arange(13) / 64
    items = [
        (TraceName("trace"), ("t", x, np.sin(x), None)),
        (TraceName("blank"), ("t", x + 1 / 64, np.cos(x), None)),
    ]
    api = Api()
    api._add(items)
    o = dict(
        mode="transform",
        transform="fft",
        spectrumView="log",
        component="real",
        recipe=[dict(op="subtract", grid="chi", blank="2")],
    )
    request = {"ids": [0, 1], "o": o}
    before = api._dispatch("preview", request)
    key = api._dispatch("snapshot", request)
    other = Api()
    (_, ids), options, state = other._dispatch("restore", key)
    assert state == "complete" and options["recipe"] == o["recipe"] and options["spectrumView"] == "log"
    after = other._dispatch("preview", dict(ids=ids, o=options))
    assert before[1:] == after[1:]
    for i, item in zip(ids, items, strict=True):
        np.testing.assert_array_equal(other._items[i][1][1:3], item[1][1:3])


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
