import numpy as np
import pytest

from voltlab.desktop import app, dialogs
from voltlab.reporting.paper import chart, get_bounds


def curve():
    return (
        ("Potential (V vs. RHE)", "Current (mA)"),
        [("A", np.linspace(0.0, 2.0, 200), np.linspace(0.0, 500.0, 200), None)],
        ["A"],
    )


def test_range_interval_applies_to_visible_domain():
    style = dict(xmin="0.1", xmax="0.2", xstep="0.02", ymin="499", ystep="0.2")
    geom = {}
    svg = chart(curve(), "svg", style, geometry=geom)
    assert geom["x"] == [0.1, 0.2] and geom["y"][0] == 499
    assert b"<!-- 0.12 -->" in svg and b"<!-- 499.2 -->" in svg
    with pytest.raises(ValueError, match="密"):
        chart(curve(), "svg", dict(style, xstep=".0001"))
    with pytest.raises(ValueError, match="无效"):
        chart(curve(), "svg", dict(style, ymax="0"))


def test_stale_unit_never_crops_new_data():
    style = dict(xmin="0.1", xmax="0.2", ymin="0.1", ymax="0.2", rangeY="Current (A)")
    assert get_bounds(curve(), style) == get_bounds(curve())
    geom = {}
    chart(curve(), "svg", style, geometry=geom)
    assert geom["rangeReset"] and geom["x"][1] >= 2 and geom["y"][1] >= 500
    chart(curve(), "svg", dict(style, rangeY=curve()[0][1]), geometry=geom)
    assert geom["x"] == [0.1, 0.2]


def test_frequency_zoom_has_interior_ticks():
    data = (("Frequency (Hz)", "|Z| (Ω)"), [("Z", np.array([1, 10, 100, 1000]), np.ones(4), None)], [])
    geometry = {}
    svg = chart(data, "svg", dict(xmin="97", xmax="267"), geometry=geometry)
    assert geometry["log"] and geometry["x"] == [97, 267]
    assert b"<!-- 150 -->" in svg and b"<!-- 200 -->" in svg
    with pytest.raises(ValueError, match="正数"):
        chart(data, "svg", dict(xmin="-1", xmax="267"))


def test_cursor_excludes_points_outside_view_and_svg_exports(monkeypatch):
    a = app.Api()
    a._add([("A", ("E", np.array([0.0, 0.98, 1.01]), np.array([0.0, 1.0, 1.0]), None))])
    settings = dict(mode="raw", paper=dict(unit="A", xmin="0", xmax="1", ymin="0", ymax="1"))
    payload = dict(ids=[0], o=settings)
    a._dispatch("preview", payload)
    assert a._dispatch("point", dict(x=0.999, y=1.0, w=500, h=300))[2] == 2
    monkeypatch.setattr(dialogs, "save_as", lambda name, content: (name, content))
    name, data = a._dispatch("svg", payload)
    assert name.endswith(".svg") and b"<svg" in data and b"<!-- 0.2 -->" in data
    with pytest.raises(ValueError, match="全程"):
        a._dispatch("svg", dict(ids=[0], o=dict(settings, limit=30)))


@pytest.mark.parametrize("freq", [[1.0, 10.0], [1.0, 79443.305], [0.1, 1.0e5], [0.1, 0.2], [2000.0]])
def test_bode_automatic_limits_keep_endpoints_clear(freq):
    x = np.asarray(freq, dtype=np.float32)
    data = (("Frequency (Hz)", "Phase (°)"), [("Z", x, np.ones(len(x)), None)], [])
    (low, high, step), _ = get_bounds(data)
    assert step is None and low > 0
    span = np.log(high / low)
    assert np.log(x.min() / low) / span > 0.019
    assert np.log(high / x.max()) / span > 0.019
    assert high / low < 10 ** (np.ceil(np.log10(max(freq))) - np.floor(np.log10(min(freq))) + 0.4)


@pytest.mark.parametrize("bad", [0, -1, np.nan, np.inf])
def test_bode_bad_frequency_explains_scale(bad):
    with pytest.raises(ValueError, match="正数"):
        get_bounds((("Frequency (Hz)", "Phase (°)"), [("Z", np.array([bad, 2.0]), np.ones(2), None)], []))


@pytest.mark.parametrize(
    "kind,unit_key,first_label,later_label,small,large,area",
    [
        ("t", "unit", "Current (nA)", "Current (mA)", 2e-9, 2e-3, ""),
        ("t", "unit", "Current density (nA cm⁻²)", "Current density (mA cm⁻²)", 2e-9, 2e-3, "1"),
        ("U", "voltageUnit", "Voltage (nV)", "Voltage (V)", 2e-9, 2.0, ""),
        ("C", "chargeUnit", "Charge (nC)", "Charge (C)", 2e-9, 2.0, ""),
    ],
)
def test_auto_unit_keeps_manual_zoom_on_new_large_sample_and_export(
    kind, unit_key, first_label, later_label, small, large, area
):
    from copy import deepcopy
    from io import BytesIO

    from openpyxl import load_workbook

    from voltlab.reporting.preview import frame
    from voltlab.reporting.workbook import book
    from voltlab.workflow.pipeline import prepare

    def trace(values):
        return [(kind, (kind, np.arange(1.0, len(values) + 1), np.array(values), None))]

    base = dict(mode="raw", area=area, paper={unit_key: "auto"})
    first_data = trace([small, small])
    assert prepare(first_data, deepcopy(base))[0] == ("Time (s)", first_label)

    # The UI's zoom payload keeps the labels on which the manual bounds were set.
    zoom = deepcopy(base)
    zoom["paper"].update(rangeX="Time (s)", rangeY=first_label, xmin="1", xmax="1.5", ymin="1", ymax="3")
    source = trace([small, small, large])
    result = prepare(source, zoom)
    assert result[0] == ("Time (s)", first_label)
    geom = frame(result, zoom)[-1]
    assert geom["x"] == [1, 1.5] and geom["y"] == [1, 3]
    assert not geom.get("rangeReset")

    # Export the actual same plot view. The workbook still keeps every raw row,
    # including the new sample outside the displayed axes.
    exported = {}
    svg = chart(result, "svg", zoom["paper"], geometry=exported)
    assert exported["x"] == geom["x"] and exported["y"] == geom["y"]
    assert first_label.encode() in svg
    wb = load_workbook(BytesIO(book(result, source, zoom)), read_only=True, data_only=True)
    raw_rows = list(wb["原始1"].values)
    assert len(raw_rows) == 5
    assert raw_rows[-1][1] == pytest.approx(large)
    wb.close()
    np.testing.assert_array_equal(source[0][1][2], [small, small, large])

    # Full-range (including double-click) clears the bounds but not the unit chooser.
    auto = prepare(source, deepcopy(base))
    assert auto[0][1] == later_label
    assert get_bounds(auto)[1][1] >= max(auto[1][0][2])


def test_unit_freeze_never_reuses_other_physical_quantity():
    from voltlab.workflow.pipeline import prepare

    raw = [("A", ("t", np.array([1.0, 2.0]), np.array([2e-3, 3e-3]), None))]
    cfg = dict(
        area="1",
        mode="raw",
        paper=dict(
            unit="auto",
            xmin="1",
            xmax="1.4",
            rangeX="Time (s)",
            ymin="1",
            ymax="3",
            rangeY="Current (nA)",
        ),
    )
    result = prepare(raw, cfg)
    assert result[0][1] == "Current density (mA cm⁻²)"
    geom = {}
    chart(result, "svg", cfg["paper"], geometry=geom)
    assert geom["x"] == [1, 1.4]
    assert geom["rangeReset"] and geom["rangeResetAxes"] == ["y"]
    assert geom["y"][0] < 2 and geom["y"][1] > 3


@pytest.mark.parametrize("level", [-2e-9, 0, 2e-9])
def test_flat_micro_signal_bounds_match_scale(level):
    from voltlab.reporting.preview import stage_limits

    data = (("Time (s)", "Current (A)"), [("A", np.arange(4.0), np.full(4, level), None)], [])
    lo, hi, _ = get_bounds(data)[1]
    assert lo < level < hi
    assert hi - lo < (1e-9 if level else 1)
    staged = stage_limits([dict(first=1, last=4)], data[1][0][2])
    a, b = staged[0]["zoomY"]
    assert a < level < b
    assert b - a < (1e-9 if level else 1)
