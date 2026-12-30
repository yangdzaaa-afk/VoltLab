"""Graph time units are a display layer over immutable seconds coordinates."""

import csv
import io
from copy import deepcopy

import numpy as np
import pytest
from matplotlib.figure import Figure
from openpyxl import load_workbook

from voltlab.data import TraceName
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.formats.dataio import bundle
from voltlab.reporting import appearance, panels, time_axis
from voltlab.reporting.paper import chart
from voltlab.reporting.preview import capture_bounds, frame
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def item(duration=7200, *, kind="t", name="curve"):
    label = TraceName(name)
    label.technique = "i-t" if kind == "t" else "CP"
    x = np.linspace(0, duration, 5)
    y = np.full(5, 0.003 if kind == "t" else 0.1)
    return label, (kind, x, y, None)


def options(unit="auto", **paper):
    return dict(mode="raw", paper=dict(unit="A", timeUnit=unit, **paper))


def axes_for(result, o, bounds=None):
    fig = Figure(figsize=(6, 4))
    geometry = {}
    ax = chart(result, None, o["paper"], bounds, geometry, panel=(fig, [0.2, 0.2, 0.7, 0.7], 1.0))
    return ax, geometry


@pytest.mark.parametrize(
    "duration,unit,divisor", [(59, "s", 1), (60, "min", 60), (3599, "min", 60), (3600, "h", 3600)]
)
def test_auto_duration_uses_actual_elapsed_extent_not_padded_ticks(duration, unit, divisor):
    i = item(duration)
    o = options()
    result = prepare([i], o)
    ax, geom = axes_for(result, o)
    assert ax.get_xlabel() == f"Time ({unit})"
    assert geom["timeAxis"] == dict(unit=unit, divisor=divisor, label=f"Time ({unit})")
    assert geom["x"][1] >= duration
    assert result[0][0] == "Time (s)"
    np.testing.assert_array_equal(ax.lines[0].get_xdata(), i[1][1])
    # SVG export uses the same formatter/legend as the desktop preview.
    svg = chart(result, "svg", o["paper"])
    assert f"Time ({unit})".encode() in svg
    if unit == "h":
        assert chart(result, "png", o["paper"]).startswith(b"\x89PNG")
        assert chart(result, "pdf", o["paper"]).startswith(b"%PDF")


@pytest.mark.parametrize("unit,divisor", [("s", 1), ("min", 60), ("h", 3600)])
def test_manual_range_cursor_and_annotation_remain_seconds(unit, divisor):
    i = item()
    anchor = dict(x=3600, y=0.003, text="middle", point=[1, 3], color="#233849")
    o = options(
        unit,
        xmin="1800",
        xmax="5400",
        xstep="1800",
        ymin="0.002",
        ymax="0.004",
        rangeX="Time (s)",
        xLabel="Elapsed time (s)",
        annotations=dict(labels=["Time (s)", "Current (A)"], items=[anchor]),
    )
    result = prepare([i], o)
    ax, geom = axes_for(result, o)
    assert ax.get_xlabel() == f"Elapsed time ({unit})"
    assert tuple(geom["x"]) == (1800.0, 5400.0)  # physical range is not divided
    assert geom["timeAxis"]["divisor"] == divisor
    assert geom["markBoxes"][0]["u"] == pytest.approx(0.5)  # fixed physical anchor
    assert not geom.get("annotationsHidden") and not geom.get("rangeReset")
    fmt = ax.xaxis.get_major_formatter()
    assert float(fmt(3600, 0).replace("−", "-")) == pytest.approx(3600 / divisor)
    api = Api()
    api._add([i])
    api._dispatch("preview", dict(ids=[0], o=deepcopy(o)))
    p = api._dispatch("point", dict(x=0.5, y=0.5, w=500, h=500))
    assert p[2] == 3 and p[3] == 3600 and p[5] == pytest.approx(0.5)
    # Underlying current and integration do not depend on the display scale.
    cfg = dict(mode="window", fromX=1800, toX=5400, paper=dict(unit="A", timeUnit=unit))
    measured = prepare([i], cfg)
    ref = prepare([i], dict(cfg, paper=dict(unit="A", timeUnit="s")))
    assert measured[0] == ref[0] and measured[1].metrics == ref[1].metrics
    np.testing.assert_array_equal(measured[1][0][1], ref[1][0][1])


def test_visible_numeric_table_and_excel_versus_raw_csv(tmp_path, monkeypatch):
    i = item()
    o = options("h")
    api = Api()
    api._add([i])
    p = dict(ids=[0], o=o)
    shown = api._dispatch("dataTable", p | dict(derived=True))
    raw = api._dispatch("dataTable", p)
    assert shown["headers"][0] == "Time (h)" and raw["headers"][0] == "t/s"
    assert shown["rows"][-1][0] == 2 and raw["rows"][-1][0] == 7200
    saved = {}
    monkeypatch.setattr(dialogs, "save_as", lambda n, data: saved.setdefault(n, data))
    api._dispatch("csv", p | dict(derived=True))
    api._dispatch("csv", p)
    shown_csv = list(csv.reader(io.StringIO(saved["VoltLab-结果-1.csv"].decode("utf-8-sig"))))
    assert shown_csv[0][0] == "Time (h)" and float(shown_csv[-1][0]) == 2
    path = tmp_path / "raw.csv"
    path.write_bytes(saved["VoltLab-原始-1.csv"])
    ((_, actual),) = bundle(path)
    np.testing.assert_array_equal(actual[1], i[1][1])
    result = prepare([i], o)
    wb = load_workbook(io.BytesIO(book(result, [i], o)), read_only=True)
    assert list(wb["结果1"].values)[1][0] == "Time (h)"
    assert list(wb["结果1"].values)[-1][0] == 2
    assert list(wb["原始1"].values)[1][0] == "t/s"
    assert list(wb["原始1"].values)[-1][0] == 7200
    wb.close()
    run = sessions.Session([i], o, 1, tmp_path)
    run.save_analysis()
    restored, settings, _ = sessions.load(run.path)
    assert settings["paper"]["timeUnit"] == "h"
    np.testing.assert_array_equal(restored[0][1][1], i[1][1])
    assert frame(prepare(restored, settings), settings)[-1]["timeAxis"]["unit"] == "h"


def test_fixed_live_plan_starts_in_hours_even_at_first_seconds_and_zoom_preserves_unit():
    name, _ = item()
    name.metadata = {
        "格式": "VoltLab 接收记录 VLRX/1",
        "方法": "i-t",
        "有效点数": 2,
        "计划点数": 7200,
        "采样间隔 / s": 1,
        "接收状态": "正在接收",
    }
    early = name, ("t", np.array([1.0, 2.0]), np.array([0.001, 0.002]), None)
    o = options()
    result = prepare([early], o)
    bounds = capture_bounds(result, o)
    assert bounds[0][:2] == (0, 7200)
    f = frame(result, o, bounds)
    assert f[-1]["timeAxis"]["unit"] == "h" and f[-1]["x"] == [0, 7200]
    zoom = options(xmin="0", xmax="3")
    assert capture_bounds(result, zoom) is None
    g = frame(result, zoom)[-1]
    assert g["timeAxis"]["unit"] == "h" and g["x"] == [0, 3]
    name.metadata["接收状态"] = "异常截断"
    # Once an incomplete record ends, auto uses actual elapsed data, never the old plan.
    final = prepare([early], o)
    assert frame(final, o)[-1]["timeAxis"]["unit"] == "s"


def test_shared_time_axis_same_unit_and_non_time_unchanged():
    items = [item(30, name="short"), item(7200, name="long")]
    config = dict(entries=[dict(id=0), dict(id=1)], style=dict(timeUnit="auto"), share="x")
    values = panels.panel_data(config, items, prepare)
    assert values[0].style["timeUnit"] == values[1].style["timeUnit"] == "h"
    assert values[0].bounds[0] == values[1].bounds[0]
    fig = panels.draw(values, 2, 1)
    assert [a.get_xlabel() for a in fig.axes] == ["Time (h)", "Time (h)"]
    raw = (("Potential (V)", "Current (A)"), [("x", np.array([0.1, 0.2]), np.array([1, 2]), None)], [])
    o = options("h")
    ax, geom = axes_for(raw, o)
    assert ax.get_xlabel() == "Potential (V)" and "timeAxis" not in geom
    assert time_axis.display_table(raw, o["paper"]) is raw
    assert appearance.preferences({"timeUnit": "min"}) == {"timeUnit": "min"}
    with pytest.raises(ValueError, match="timeUnit"):
        appearance.preferences({"timeUnit": "day"})


def test_live_it_envelope_keeps_extrema_edges_zoom_and_all_export_points():
    x = np.arange(1, 216001, dtype=float) * 400 / 1000
    y = np.zeros_like(x)
    y[24:26] = [0.005, -0.003]
    y[-3:] = [-0.006, 0.007, 0.001]
    xx, yy = time_axis.visible_path(x, y, (x[-1], 0))
    assert len(xx) <= 8192 and np.all(np.diff(xx) > 0)
    assert (xx[0], xx[-1]) == (x[0], x[-1])
    np.testing.assert_array_equal(yy[yy != 0], y[y != 0])
    close = time_axis.visible_path(x, y, (x[20], x[30]))
    np.testing.assert_array_equal(close[0], x[19:32])
    np.testing.assert_array_equal(close[1], y[19:32])
    gap = y.copy()
    gap[45] = np.nan
    assert time_axis.visible_path(x, gap, (0, 86400))[1] is gap
    name = TraceName("i-t")
    name.technique = "i-t"
    o = dict(options(), capture={"method": "i-t"})
    result = prepare([(name, ("t", x, y, None))], o)
    drawing = frame(result, o)
    assert drawing[-1]["livePath"] == dict(received=len(x), drawn=len(xx))
    assert drawing[-1]["timeAxis"]["unit"] == "h"
    assert drawing[3][0] == [86400, 0.001]
    np.testing.assert_array_equal(result[1][0][1], x)
    np.testing.assert_array_equal(result[1][0][2], y)
    axes, geom = axes_for(result, o)
    assert "livePath" not in geom
    np.testing.assert_array_equal(axes.lines[0].get_xdata(), x)
