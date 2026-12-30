"""Offline native-export contract; not evidence that Origin executed an OPJU event."""

import hashlib
import io
from copy import deepcopy
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook
from scipy.stats import linregress

from voltlab.data import TraceName
from voltlab.reporting.origin import schema, sheets, specification, transfer
from voltlab.reporting.paper import STYLE
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare


@pytest.fixture(autouse=True)
def small_images(monkeypatch):
    # The same renderer and artists are used at reduced raster DPI.
    monkeypatch.setitem(STYLE, "exportDpi", 72)


def trace(name, x, y, kind="E", method="LSV", f=None):
    n = TraceName(name)
    n.technique = method
    if kind == "E":
        n.metadata = {
            "测量条件": {"basis": "raw", "ref": {"kind": "total", "offset": "0.2"}, "area": "0.5"}
        }
    return n, (kind, np.array(x, dtype=float), np.array(y, dtype=float), f)


def tafels():
    # Intentionally non-collinear (otherwise measurement and fit are indistinguishable).
    x1 = np.array([-0.01, -0.033, -0.061, -0.092, -0.118, -0.154, -0.20])
    x2 = np.array([-0.02, -0.037, -0.075, -0.121, -0.163, -0.18])
    y1 = -0.5 * 10 ** np.array([-1, -0.3, 0.2, 0.6, 1.1, 1.6, 1.9]) / 1000
    y2 = -0.5 * 10 ** np.array([-1, -0.7, -0.2, 0.1, 0.6, 0.9]) / 1000
    return [trace("first.csv", x1, y1), trace("second.csv", x2, y2)]


def test_two_tafel_sources_share_fit_values_and_actual_artists_with_workbook():
    items = tafels()
    raw_before = deepcopy(items)
    options = dict(mode="tafel", basis="original", area="0.5", low=-0.165, high=-0.03, eq=0.0)
    result = prepare(items, deepcopy(options))
    spec, png = specification.build(result, items, options)
    ws = sheets.sheets(spec)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(spec["native"]["lines"]) == 4  # one fit and one measured series per source
    assert len(spec["result"]) == len(spec["raw"]) == 2
    expected = []
    for i, (name, (_, p, current, _)) in enumerate(items):
        mask = (p >= options["low"]) & (p <= options["high"])
        x, y = np.log10(abs(current[mask]) * 1000 / 0.5), p[mask] * 1000
        fit = linregress(x, y)
        expected.append([fit.slope, fit.intercept, fit.rvalue**2])
        regression, measured = spec["native"]["lines"][2 * i : 2 * i + 2]
        assert regression["line"] == "-" and measured["line"].casefold() == "none"
        assert len(regression["x"]) == 2
        np.testing.assert_allclose(regression["x"], [min(x), max(x)])
        np.testing.assert_allclose(regression["y"], regression["x"] * fit.slope + fit.intercept)
        np.testing.assert_allclose(measured["x"], x, atol=1e-15)
        np.testing.assert_allclose(measured["y"], y)
        assert measured["label"] == name.removesuffix(".csv")
        assert regression["color"] == measured["color"]
        np.testing.assert_array_equal(spec["raw"][i][2][0], p)
        np.testing.assert_array_equal(spec["raw"][i][2][1], current)
        np.testing.assert_allclose(spec["result"][i][2][0], x)
        np.testing.assert_allclose(spec["result"][i][2][1], y)
        for j, line in enumerate((regression, measured)):
            np.testing.assert_array_equal(ws["Plot"][4 * i + 2 * j][3], line["x"])
            np.testing.assert_array_equal(ws["Plot"][4 * i + 2 * j + 1][3], line["y"])
    assert not np.allclose(expected[0], expected[1])
    np.testing.assert_allclose(result[1].tafel, expected)
    assert ws["Fit"][0][3] == ["first.csv", "second.csv"]
    np.testing.assert_allclose(np.column_stack([v[3] for v in ws["Fit"][1:]]), expected)
    wb = load_workbook(io.BytesIO(book(result, items, options)), read_only=True, data_only=True)
    try:
        vals = list(wb["Tafel 拟合"].values)
        assert [v[0] for v in vals[1:]] == ["first.csv", "second.csv"]
        np.testing.assert_allclose([v[1:4] for v in vals[1:]], expected)
        assert [v[4] for v in vals[1:]] == [len(t[1]) for t in result[1]]
        for i, (_, (_, p, current, _)) in enumerate(items, 1):
            vals = list(wb[f"原始{i}"].values)
            np.testing.assert_allclose(np.array(vals[2:]), np.column_stack([p, current]))
    finally:
        wb.close()
    shifted = prepare(
        items,
        dict(options, basis="raw", ref={"kind": "total", "offset": 0.2}, low=0.035, high=0.17, eq=0.2),
    )
    np.testing.assert_allclose(shifted[1].tafel, expected)
    for (_, d), (_, old) in zip(items, raw_before, strict=True):
        np.testing.assert_array_equal(d[1], old[1])
        np.testing.assert_array_equal(d[2], old[2])


@pytest.mark.parametrize(
    "x,y,err",
    [([0.1] * 4, [1, 2, 3, 4], "电位需有可辨识"), ([0.1, 0.2, 0.3, 0.4], [1] * 4, "电流密度需有可辨识")],
)
def test_reject_unidentifiable_tafel_axis(x, y, err):
    with pytest.raises(ValueError, match=err):
        prepare(
            [trace("bad", x, y)], dict(mode="tafel", basis="original", area="1", low=-1, high=1, eq=0)
        )


def test_build_releases_all_input_aliases_before_slow_worker(tmp_path):
    item = trace("source.csv", [0, 0.12, 0.3], [0.001, 0.003, 0.004])
    name, (_, x, y, _) = item
    name.source = {"记录序号": np.array([1, 2, 3], dtype=np.int64)}
    options = dict(mode="raw", basis="original", paper=dict(unit="A"))
    result = prepare([item], options)
    spec, _ = specification.build(result, [item], options)
    expected = deepcopy(spec)
    x[:] = 999
    y[:] = -999
    name.source["记录序号"][:] = 99
    name.metadata["测量条件"]["area"] = "20"
    options["paper"]["unit"] = "mA"
    result[2].append("late change")
    for k in ("raw", "result"):
        for actual, old in zip(spec[k][0][2], expected[k][0][2], strict=True):
            np.testing.assert_array_equal(actual, old)
        assert spec[k][0][3] == expected[k][0][3]
    assert spec["metadata"] == expected["metadata"]
    workbook = sheets.sheets(spec)
    transfer.write(tmp_path, workbook)
    restored = transfer.read(tmp_path)
    assert tuple(restored) == sheets.SHEETS
    for key in workbook:
        for actual, old in zip(restored[key], workbook[key], strict=True):
            assert actual[:3] == list(old[:3])
            np.testing.assert_array_equal(actual[3], old[3])
    # Binary fixture identity is checked by the worker before COM loading.
    assert hashlib.sha256(transfer.TEMPLATE.read_bytes()).hexdigest() == transfer.TEMPLATE_HASH
    assert (Path(tmp_path) / "columns.json").is_file()


def test_time_zoom_uses_display_hours_once_and_keeps_full_raw_seconds_and_gaps():
    item = trace("segmented.csv", [0, 1800, 3600, 5400, 7200], [1, 3, 2, 4, 3], "t", "i-t")
    item[0].gap_indices = np.array([2])
    options = dict(
        mode="raw",
        paper=dict(unit="A", timeUnit="h", rangeX="Time (s)", xmin="1800", xmax="5400", xstep="1800"),
    )
    result = prepare([item], options)
    spec, _ = specification.build(result, [item], options, partial=True)
    ws = sheets.sheets(spec)
    x = spec["native"]["x"]
    assert x["limits"] == [0.5, 1.5]
    assert x["step"] == 0.5 and x["title"]["text"] == "Time (h)"
    assert spec["metadata"]["labels"][0] == "Time (s)"
    assert spec["metadata"]["display_labels"][0] == "Time (h)"
    assert spec["metadata"]["partial"] is True
    assert ws["View"][0][3][schema.ROWS["rendered"] - 1] == 0
    np.testing.assert_array_equal(ws["Raw"][0][3], item[1][1])
    np.testing.assert_array_equal(ws["Results"][0][3], item[1][1] / 3600)
    np.testing.assert_array_equal(ws["Plot"][0][3], [0, 0.5, schema.MISSING, 1, 1.5, 2])
    assert ws["Plot"][1][3][2] == schema.MISSING
    assert len(ws["Raw"][1][3]) == 5


def test_unsupported_multicolumn_legend_and_narrow_log_ticks_are_explicit():
    items = [trace(f"curve{i}", [0, 1, 2], [0.001, 0.002, 0.003]) for i in range(8)]
    opt = dict(mode="raw", basis="rhe", paper=dict(legend="on", unit="A"))
    result = prepare(items, opt)
    with pytest.raises(ValueError, match="多栏图例"):
        specification.build(result, items, opt)
    # All eight curves remain exportable when the user intentionally hides the legend.
    opt["paper"]["legend"] = "off"
    spec, _ = specification.build(result, items, opt)
    assert len(spec["native"]["lines"]) == 8 and spec["native"]["legend"] is None
    item = trace(
        "eis.csv", np.arange(7), np.arange(7) + 0.1, "Z", "EIS", np.array([1, 2, 5, 10, 20, 50, 100])
    )
    opt = dict(mode="bode", paper=dict(rangeX="Frequency (Hz)", xmin="1.5", xmax="8"))
    result = prepare([item], opt)
    with pytest.raises(ValueError, match="窄范围对数轴"):
        specification.build(result, [item], opt)
    spec, _ = specification.build(result, [item], dict(mode="bode"))
    assert spec["native"]["x"]["logarithmic"] is True


def test_origin_reserved_values_do_not_silently_corrupt_raw_data():
    for bad in (np.array([2**53 + 1], dtype=np.int64), np.array([schema.MISSING]), np.array([np.nan])):
        with pytest.raises(ValueError, match="原始整数|保留的缺测值"):
            sheets.numeric("Raw", bad)


def test_unrepresentable_tick_precision_and_unsafe_origin_substitution_fail_before_write():
    item = trace("plain", [0.0, 0.5, 1.0], [1.0e-17, 2.0e-17, 3.0e-17])
    opt = dict(mode="raw", basis="original", paper=dict(unit="A"))
    spec, _ = specification.build(prepare([item], opt), [item], opt)
    with pytest.raises(ValueError, match="坐标精度"):
        sheets.sheets(spec)
    labelled = trace("literal$(1+1).csv", [0.0, 0.5, 1.0], [0.1, 0.2, 0.3])
    opt["paper"]["legend"] = "on"
    spec, _ = specification.build(prepare([labelled], opt), [labelled], opt)
    with pytest.raises(ValueError, match="变量引用"):
        sheets.sheets(spec)
