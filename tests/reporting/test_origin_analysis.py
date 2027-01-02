"""Exercise the real host-independent encoder on selected synthetic analysis views."""

import numpy as np
import pytest

from tests.analysis.test_autopeak import two_cycles
from tests.analysis.test_capacitance import capacitive_curves
from tests.analysis.test_manual import config, sweep
from tests.desktop.test_opju_standalone_route import no_com as no_com
from tests.reporting.test_origin_specification import tafels
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.reporting.origin import pair, runtime, sheets, specification
from voltlab.reporting.origin import standalone_catalog as codec
from voltlab.reporting.origin import standalone_runtime as standalone
from voltlab.reporting.paper import STYLE
from voltlab.workflow.pipeline import prepare


@pytest.fixture(autouse=True)
def small_images(monkeypatch):
    monkeypatch.setitem(STYLE, "exportDpi", 72)


def verify(data, book):
    assert data.startswith(b"CPYUA ")
    manifest = {"schema": codec.schema_of(book), "container_build": codec.container(data)}
    assert codec.verify_output(data, manifest, book) == sum(
        len(c[3]) for cols in book.values() for c in cols
    )


def values(book, title, sheet="Results"):
    return np.concatenate([c[3] for c in book[sheet] if c[0] == title])


def test_selected_cycle_and_manual_marks_reach_native_desktop_export(no_com, monkeypatch, tmp_path):
    captured = []
    write = runtime.encode_prepared

    def encode(plan):
        captured.append(plan.workbook)
        return write(plan)

    monkeypatch.setattr(runtime, "encode_prepared", encode)
    api = Api()
    items = [sweep(), two_cycles()]
    api._add(items)
    options = dict(
        mode="autopeak",
        basis="raw",
        ref=dict(kind="total", offset=0.61),
        area=".2",
        peakShape="gaussian",
        scan="50",
        cycle="2",
        paper={"unit": "mA"},
    )
    selected = dict(ids=[1], o=options)
    path = tmp_path / "peaks.opju"
    monkeypatch.setattr(dialogs, "select_destination", lambda _: path)
    rejected = api.call("opju", selected)
    assert not rejected["ok"] and "峰区显示" in rejected["error"] and not path.exists()
    options["peakStyle"] = "outline"
    answer = api.call("opju", selected)
    assert answer["ok"], answer
    book = captured[-1]
    verify(path.read_bytes(), book)
    assert len(book["Raw"]) == 2 and len(book["Raw"][0][3]) == 2400 and len(book["Results"][0][3]) == 1200
    assert len(book["Plot"]) == 14
    # A solid Origin symbol inherits the edge colour. A contrasting white
    # edge made both peak tips disappear on the exported white background.
    style = {col[0]: col[3] for col in book["Style"]}
    markers = style["type"] == 201
    assert sum(markers) == 2
    assert all(style["edge"][markers] != 0x1FFFFFF)
    np.testing.assert_array_equal(style["edge"][markers], style["face"][markers])
    np.testing.assert_array_equal(values(book, "峰点序号"), [1491, 2110])
    np.testing.assert_array_equal(values(book, "CV 圈号"), [2, 2])
    np.testing.assert_allclose(values(book, "Ep / V"), values(book, "原始 Ep / V") + 0.61)
    np.testing.assert_allclose(values(book, "电量 / C"), 20 * values(book, "面积 / (V A)"))
    assert np.prod(values(book, "电量 / C")) < 0
    assert "手动输入" in book["Record"][2][3]
    assert [c[2] for c in book["Results"][2:4]] == ["X", "Y"]
    assert [c[0] for c in book["Results"][2:4]] == ["Ep / V", "ip / A"]
    path = tmp_path / "baseline.opju"
    manual = dict(config(), peakStyle="outline")
    reply = api.call("opju", dict(ids=[0], o=manual))
    assert reply["ok"], reply
    book = captured[-1]
    verify(path.read_bytes(), book)
    np.testing.assert_allclose(values(book, "净电量 / C"), [2.5e-6, -1.375e-6])
    np.testing.assert_allclose(values(book, "ip / A"), [2e-6, -2e-6])
    assert "manualData" in book["Record"][1][3]
    assert sorted(p.name for p in tmp_path.glob("*.opju")) == ["baseline.opju", "peaks.opju"]


@pytest.mark.parametrize("density", [False, True])
def test_cdl_and_ecsa_from_actual_branches_with_reverse_scan_first(density):
    items, rates = capacitive_curves()
    n, (_, x, y, _) = items[0]
    items[0] = n, ("E", x[::-1], y[::-1], None)
    options = dict(
        mode="cap",
        basis="original",
        target=".037",
        area=".4" if density else "",
        cs="40" if density else "",
    )
    result = prepare(items, options)
    spec, _ = specification.build(result, items, options)
    book = sheets.sheets(spec)
    verify(standalone.encode(book, "single"), book)
    base = 6e-6 + 1.2e-6 * 0.037
    delta = np.asarray(rates) * 1.6e-6 + 2e-6
    np.testing.assert_allclose(values(book, "I increasing E (A)"), base + np.r_[-delta[0], delta[1:]])
    np.testing.assert_allclose(values(book, "I decreasing E (A)"), base - np.r_[-delta[0], delta[1:]])
    np.testing.assert_allclose(values(book, "|ΔI|/2 (A)"), delta)
    np.testing.assert_allclose(values(book, "Cdl (mF)"), [1.6])
    assert len(book["Raw"]) == 2 * len(items)
    suffix = " cm⁻²" if density else ""
    scale = 0.4 if density else 1
    np.testing.assert_allclose(values(book, f"Slope (F{suffix})", "Fit"), [1.6e-3 / scale])
    np.testing.assert_allclose(values(book, f"Intercept (mA{suffix})", "Fit"), [0.002 / scale])
    if density:
        np.testing.assert_allclose(values(book, "Cdl/area (mF cm⁻²)"), [4])
        np.testing.assert_allclose(values(book, "ECSA (cm²)"), [40])
    else:
        assert not any(c[0] in {"Cdl/area (mF cm⁻²)", "ECSA (cm²)"} for c in book["Results"])


def test_peak_charge_stays_undefined_without_a_rate_and_time_peak_keeps_seconds():
    raw = [two_cycles()]
    options = dict(
        mode="autopeak", basis="original", cycle="2", peakStyle="outline", peakShape="gaussian"
    )
    view = prepare(raw, options)
    book = sheets.sheets(specification.build(view, raw, options)[0])
    assert all(c[0] != "电量 / C" for c in book["Results"])
    assert len(values(book, "面积 / (V A)")) == 2
    t = np.arange(0, 20, 0.05)
    current = -1e-6 * (0.1 + 0.015 * t + np.exp(-(((t - 6) / 0.8) ** 2)))
    items = [("timed", ("t", t, current, None))]
    opts = dict(mode="autopeak", timeSign="down", peakStyle="outline")
    result = prepare(items, opts)
    book = sheets.sheets(specification.build(result, items, opts)[0])
    verify(standalone.encode(book, "single"), book)
    np.testing.assert_allclose(values(book, "tp / s"), [6])
    np.testing.assert_allclose(values(book, "电量 / C"), [-1.41095404e-6])


def test_peak_height_regression_includes_values_and_fit():
    from tests.analysis import test_measure

    items = [test_measure.sweep(rate, 0.001 * np.sqrt(rate)) for rate in (10, 20, 40)]
    options = test_measure.options(relationship="sqrt")
    result = prepare(items, options)
    book = sheets.sheets(specification.build(result, items, options)[0])
    verify(standalone.encode(book, "single"), book)
    np.testing.assert_allclose(values(book, "拟合值"), np.sqrt([10, 20, 40]))
    np.testing.assert_allclose(values(book, "残差"), 0, atol=1e-12)
    np.testing.assert_allclose(values(book, "Slope (Y/X)", "Fit"), [1])


def test_tafel_signed_inputs_and_residuals_in_both_workbooks():
    items = tafels()
    for n, (_, x, _, _) in items:
        n.source = {"Sample #": np.arange(1, len(x) + 1)}
    options = dict(mode="tafel", basis="original", area=".5", low=-0.165, high=-0.03, eq=0.012)
    (source, fit), _ = pair.prepare_views(items, options)
    for family, book in (("single", sheets.sheets(fit)), ("pair", pair.workbook(source, fit))):
        verify(standalone.encode(book, family), book)
        j, eta, fitted = [], [], []
        for (name, (_, x, y, _)), row in zip(items, fit["metadata"]["tafel"], strict=True):
            selected = (x >= options["low"]) & (x <= options["high"])
            signed = y[selected] * 2000
            j.extend(signed)
            eta.extend((x[selected] - 0.012) * 1000)
            fitted.extend(row["slope_mV_dec"] * np.log10(abs(signed)) + row["intercept_mV"])
        np.testing.assert_allclose(values(book, "j (mA cm⁻²)"), j)
        np.testing.assert_allclose(values(book, "Fitted η (mV)"), fitted)
        np.testing.assert_allclose(values(book, "Residual η (mV)"), np.subtract(eta, fitted))
        np.testing.assert_array_equal(values(book, "Sample #", "Raw"), np.r_[1:8, 1:7])
        if family == "pair":
            np.testing.assert_array_equal(values(book, "Sample #", "Raw2"), np.r_[1:8, 1:7])
            assert len(book["Plot2"]) == 8
            np.testing.assert_array_equal(book["Results2"][1][3], book["Fit2"][1][3])


@pytest.mark.parametrize("view", ["nyquist", "bode", "phase", "residual", "relative"])
def test_circuit_views_keep_original_point_identity_and_model_status(view):
    from voltlab.analysis.impedance.model import Circuit, preset

    f = np.array([100, 1, 10, 10000, 1000, 0.1, 100.0])
    model = preset()
    predicted = Circuit(model).solve(f)
    z = predicted + np.arange(1, 8) * (0.3 - 0.4j)
    items = [("A fit", ("Z", z.real, -z.imag, f))]
    paper = {} if view == "nyquist" else dict(rangeX="Frequency (Hz)", xmin="1", xmax="1000")
    options = dict(mode="circuit", circuit=dict(view=view, model=model, skip="3"), paper=paper)
    result = prepare(items, options)
    spec, png = specification.build(result, items, options)
    book = sheets.sheets(spec)
    verify(standalone.encode(book, "single"), book)
    assert png.startswith(b"\x89PNG")
    np.testing.assert_array_equal(values(book, "-Im/Ω", "Raw"), -z.imag)
    assert ("Circuit 1", "Status", "模型对照") in spec["extracted"][1]
    diag = {c[0]: c[3] for c in book["Results"] if c[1] == "Circuit 1"}
    np.testing.assert_array_equal(diag["Frequency (Hz)"], f)
    np.testing.assert_array_equal(diag["Original point #"], np.arange(1, 8))
    np.testing.assert_array_equal(diag["Included (1=yes)"], [1, 1, 0, 1, 1, 1, 1])
    np.testing.assert_array_equal(diag["Data Im (Ω)"], z.imag)
    np.testing.assert_array_equal(diag["Model Re (Ω)"], predicted.real)
    np.testing.assert_array_equal(diag["Model − data Im (Ω)"], (predicted - z).imag)
    np.testing.assert_array_equal(diag["Model − data Re (Ω)"], (predicted - z).real)
    axis = dict(zip(book["View"][1][3], book["View"][0][3], strict=True))
    if view != "nyquist":
        assert (axis["xlog"], axis["xmin"], axis["xmax"]) == (1, 1, 1000)
    if view in ("nyquist", "bode", "phase"):
        assert book["Results"][0][1] == "A fit"
        assert book["Plot"][1][0] == "A fit"
        assert any(c[1] == "A fit model" for c in book["Results"])
        assert book["Plot"][-1][0] == "Model"
        ordered = predicted[np.argsort(-f, kind="stable")]
        expected = {"nyquist": -ordered.imag, "phase": -np.angle(ordered, deg=True), "bode": abs(ordered)}
        np.testing.assert_allclose(book["Plot"][-1][3], expected[view])
    else:
        used = diag["Included (1=yes)"].astype(bool)
        delta = (predicted - z)[used]
        if view == "relative":
            delta *= 100 / abs(z[used])
        np.testing.assert_allclose(book["Plot"][-1][3], delta.imag)


def test_circuit_fit_loses_status_after_changing_selection():
    from voltlab.analysis.impedance import results
    from voltlab.analysis.impedance.model import Circuit, grid, preset

    model = preset()
    f = grid()
    z = Circuit(model).solve(f) + 0.01j
    item = ("A", ("Z", z.real, -z.imag, f))
    config = dict(model=model, skip="3", starts=1)
    config.update(results.solve(item, config, None, None))
    for skip, status, label in [("3", "已拟合", "Fit"), ("4", "模型对照", "Model")]:
        options = dict(mode="circuit", circuit=dict(config, skip=skip))
        result = prepare([item], options)
        spec, _ = specification.build(result, [item], options)
        book = sheets.sheets(spec)
        verify(standalone.encode(book, "single"), book)
        assert book["Plot"][-1][0] == label
        assert any(c[1] == "A " + label.lower() for c in book["Results"])
        record = dict((k, v) for g, k, v in zip(*(c[3] for c in book["Record"])) if g == "Circuit 1")
        assert record["Status"] == status
        assert float(record["RMSE (Ω)"]) == result[1].details[0]["rmse"]
        assert any(key.startswith("SE ") for key in record) == (label == "Fit")


def test_selected_circuit_png_matches_standalone_export(no_com, monkeypatch, tmp_path):
    from voltlab.analysis.impedance.model import preset
    from voltlab.analysis.impedance.results import simulate

    api = Api()
    model = preset()
    source = simulate(model, dict(high=10000, low=0.1, density=5))
    api._add([sweep(), source])
    options = dict(
        mode="circuit",
        circuit=dict(model=model, view="bode", skip="3"),
        paper=dict(rangeX="Frequency (Hz)", xmin="1", xmax="1000"),
    )
    selection = dict(ids=[1], o=options)
    images = {}
    build = specification.build

    def capture(*args, **kwargs):
        spec, images["native"] = build(*args, **kwargs)
        images["book"] = sheets.sheets(spec)
        return spec, images["native"]

    path = tmp_path / "model.opju"
    monkeypatch.setattr(dialogs, "save_as", lambda name, data: images.update(png=data))
    monkeypatch.setattr(dialogs, "select_destination", lambda _: path)
    monkeypatch.setattr(specification, "build", capture)
    assert api.call("png", selection)["ok"]
    response = api.call("opju", selection)
    assert response["ok"], response
    assert images["native"] == images["png"]
    verify(path.read_bytes(), images["book"])
    assert len(images["book"]["Raw"]) == 3
    np.testing.assert_array_equal(values(images["book"], "f/Hz", "Raw"), source[1][3])

def test_legend_does_not_infer_fit_from_a_source_name():
    from voltlab.analysis.core import process
    from voltlab.reporting.appearance import traces

    freq = np.geomspace(1, 1e5, 25)
    z = 10 + 200 / (1 + 2j * np.pi * freq * 200 * 1e-5)
    items = [("Unmodified fit", ("Z", z.real, -z.imag, freq))]
    for mode, expected in [("raw", ["Unmodified fit"]), ("eis", ["Fit 1", "Unmodified fit"])]:
        rows = process(items, dict(mode=mode))[1]
        labels = traces({}, rows, ["#000000"] * len(rows))
        assert [line["defaultLabel"] for line in labels] == expected
