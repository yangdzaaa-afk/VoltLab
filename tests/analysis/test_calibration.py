import io
import json

import numpy as np
import openpyxl
import pytest

from voltlab.analysis.quantitation import studio as quant_studio
from voltlab.analysis.quantitation.calibration import compute, fit_curve, pick_index
from voltlab.analysis.quantitation.report import report, responses
from voltlab.desktop.app import Api
from voltlab.formats import cal_file
from voltlab.formats.dataio import TraceName
from voltlab.reporting.paper import chart
from voltlab.reporting.preview import frame
from voltlab.reporting.sheets.quantitation import workbook
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare


def standards(method="external", rule="linear"):
    return dict(
        method=method,
        rule=rule,
        rows=[dict(role="standard", x=i, y=i * 3 + 6) for i in range(4)],
        xunit="µM",
        yunit="µA",
        title="测试 A",
        note="Test",
    )


def options(**kw):
    return dict(
        dict(
            method="report",
            policy="first",
            quantity="concentration",
            scale="reference",
            unit="A",
            shape="gaussian",
            signal="raw",
            absolute=False,
            polarity="up",
            xunit="µM",
            species=[dict(name="A", low=-0.4, high=0.35, slope=1.5, intercept=0)],
        ),
        **kw,
    )


def item(seconds, missing=False):
    name = TraceName("test" + str(seconds))
    name.technique = "DPV"
    if seconds is not None:
        name.metadata = {"实验时间": f"2024-01-01 10:00:{seconds:02}"}
    x = np.arange(-500, 501) * 0.001
    y = (
        np.zeros_like(x)
        if missing
        else (1e-6 * np.exp(-(((x + 0.2) / 0.035) ** 2)) + 2e-6 * np.exp(-(((x - 0.17) / 0.04) ** 2)))
    )
    return name, ("E", x, y, None)


def test_cal_and_add():
    d = standards()
    d["rows"].append(dict(role="sample", y=9, dilution=4))
    _, rows, _ = compute(d)
    assert rows.stats["m"] == 3 and rows.stats["b"] == 6
    assert rows.entries[-1]["concentration"] == 4.0
    d["rows"][-1]["y"] = 22
    assert "高于" in compute(d)[1].entries[-1]["warning"]
    a = fit_curve([0, 1, 2, 3], [1, 2, 3.3, 4.1], "addition", "chi21")
    assert a["value"] == 0.9396027326583862
    assert a["weights"] == [1001, 1, 1, 1]
    assert a["slopeSE"] is None
    b = fit_curve([0, 1, 2, 3], [1, 2, 3.3, 4.1], "addition", "linear")
    assert b["value"] == pytest.approx(1.01 / 1.06)
    c = fit_curve([0, 3], [4, 8], "addition", "chi21")
    assert c["value"] == pytest.approx(3.0)
    assert c["slopeSE"] is None
    d = fit_curve([1, 2, 3], [1, 3, 6], "external", "origin")
    assert d["b"] == 0 and d["m"] == pytest.approx(25 / 14)


def test_volumetric_and_weights():
    o = standards("volume")
    o.update(
        stock=100,
        initial=20,
        rows=[dict(x=v, y=(5 * 20 + 100 * v) / (20 + v) * 3) for v in (0, 0.5, 1, 2)],
    )
    labels, rows, _ = compute(o)
    assert rows.stats["m"] == pytest.approx(3.0)
    assert rows.stats["value"] == pytest.approx(5.0)
    assert rows.entries[-1]["rawy"] != rows.entries[-1]["y"]
    r = fit_curve([0, 1, 2], [1, 2, 6], rule="weighted", weights=[1, 1, 1e-10])
    assert r["m"] == pytest.approx(1.0)
    for x, y, mode, rule in [
        ([1, 1], [2, 3], "external", "linear"),
        ([1, 2], [1, 4], "addition", "linear"),
        ([0, 1], [1, 1], "addition", "linear"),
        ([0, 1, 2], [0, 1, 2], "addition", "chi21"),
        ([0, 1], [0, 1], "external", "chi21"),
        ([0, 1], [0, 1], "addition", "origin"),
    ]:
        with pytest.raises(ValueError):
            fit_curve(x, y, mode, rule)


@pytest.mark.parametrize("key", cal_file.EXT)
def test_legacy(key, tmp_path):
    config = (
        options(method=key, absolute=key == "report", polarity="scan")
        if key in ("report", "time")
        else standards(key)
    )
    if key == "external":
        config["rows"].append(dict(role="sample", y=12))
    raw = cal_file.pack(config)
    other = cal_file.unpack(raw)
    assert other["method"] == key
    if key in ("report", "time"):
        assert other["species"][0]["slope"] == 1.5
        assert other["signal"] == "raw"
    else:
        assert other["title"] == config["title"]
        assert other["rows"][1]["y"] == 9
    if key == "external":
        assert other["rows"][-1]["role"] == "sample"
    for bad in (raw[:5], raw[:-2], raw + b"z"):
        with pytest.raises(ValueError):
            cal_file.unpack(bad)
    path = tmp_path / ("read." + cal_file.EXT[key])
    path.write_bytes(raw)
    assert quant_studio.read(path)["config"] == other


def test_missing_and_chronology():
    labels, rows, notes = report(
        [item(25), item(5), item(16, True), item(None)], options(method="time", unit="µA")
    )
    assert rows.stats["n"] == 2 and rows.stats["missing"] == 2
    assert rows.entries[0]["file"] == 2 and rows.entries[0]["count"] == 2
    assert "concentration" not in rows.entries[1]
    assert "缺实验时间" in rows.entries[-1]["warning"]
    assert rows.tags == ["gaps"]
    np.testing.assert_allclose(rows[0][1], [0, 20])
    a = rows.entries[0]["concentration"]
    _, second, _ = report([item(5)], options(unit="µA", policy="largest"))
    assert second.entries[0]["concentration"] > 1.8 * a
    assert pick_index([0.1, 0.2, 0.3], [-1, 0, 5], 0.3, 0.1) == (0, 2)
    assert pick_index([0.1, 0.2, 0.3], [-1, 0, 5], 0.1, 0.3, "index", 2) == (2, 2)
    invalid = options()
    invalid["species"] *= 2
    with pytest.raises(ValueError):
        report([item(1)], invalid)


def test_report_rhe_and_export():
    o = options(scale="rhe", unit="µA")
    o["species"][0].update(low=0.3, high=0.55)
    refs = dict(kind="total", offset=".6")
    source = [item(17), item(34, True)]
    result = prepare(source, dict(mode="report", quant=o, ref=refs, basis="raw"))
    row = result[1].entries[0]
    assert row["E"] == pytest.approx(0.4, abs=0.002) and row["original"] == pytest.approx(-0.2, abs=0.002)
    assert frame(result, {})[-1]["report"][0]["count"] == 1
    for content in (workbook(result, o), book(result, source, dict(mode="report", quant=o))):
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True)
        values = list(wb["定量数据"].values)
        assert len(values) == 3
        assert values[2][values[0].index("原样浓度")] is None
        wb.close()
    report_figure = chart(result, "svg")
    assert b"<svg" in report_figure
    text = chart(compute(standards()), "svg")
    assert b"<svg" in text
    json.dumps(frame(result, {}), allow_nan=False)


def test_responses_and_charts():
    source = [item(3)]
    d = responses(
        source, dict(mode="autopeak", peakShape="gaussian", peakSign="up"), dict(field="current")
    )
    assert len(d["rows"][0]["choices"]) == 2
    with pytest.raises(ValueError):
        responses(
            source, dict(mode="autopeak", peakShape="gaussian", peakSign="up"), dict(field="charge")
        )
    d = responses(source, dict(mode="window", fromX=-0.3, toX=-0.1), dict(field="current"))
    assert d["rows"][0]["choices"][0]["y"] == pytest.approx(1.0, rel=0.005)
    api = Api()
    api._add(source)
    response = api.call("quantPreview", dict(ids=[0], q=options(), o=dict(basis="rhe")))
    assert not response["ok"] and "RHE" in response["error"]
    assert api.call("quantPreview", dict(q=standards()))["ok"]


def test_legacy_report_signal_units_are_scaled():
    o = options(absolute=True, unit="µA", polarity="scan")
    name, (kind, x, y, f) = item(22)
    source = [(name, (kind, x, -y, f))]
    o["species"][0]["intercept"] = 0.12
    d = cal_file.unpack(cal_file.pack(o))
    assert d["unit"] == "A" and d["absolute"] and d["policy"] == "first"
    orig = report(source, o)[1].entries[0]["concentration"]
    loaded = report(source, d)[1].entries[0]["concentration"]
    assert loaded == pytest.approx(orig, rel=1e-6)
    with pytest.raises(ValueError):
        cal_file.pack(dict(o, scale="rhe"))
    for change in (dict(segment=2), dict(polarity="down"), dict(width=0.7)):
        with pytest.raises(ValueError):
            cal_file.pack(dict(o, **change))
    d = cal_file.unpack(cal_file.pack(standards("xy")))
    assert d["yunit"] == "uA"
