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
