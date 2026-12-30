"""Actual desktop preview, cursor and render paths with synthetic source data."""

from copy import deepcopy

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.desktop.app import Api
from voltlab.reporting.paper import chart
from voltlab.workflow.pipeline import prepare


def synthetic():
    # Two peaks; the old 0.40–0.60 V window is still wholly within the
    # shifted x range, making accidental selection of the wrong peak silent.
    x = np.linspace(0, 1, 101)
    y = (np.exp(-(((x - 0.50) / 0.03) ** 2)) * 10 + np.exp(-(((x - 0.30) / 0.03) ** 2)) * 5) * 1e-6
    a = Api()
    a._add([(TraceName("curve"), ("E", x, y, None))])
    return a, x.copy(), y.copy()


def opts(**kw):
    return dict(mode="raw", basis="original", conditionMode="confirmed", paper={"unit": "µA"}, **kw)


def changed(o):
    return dict(o, basis="raw", ref={"kind": "total", "offset": 0.2}, area="0.5", paper={"unit": "mA"})


def test_real_preview_window_old_display_numbers_select_wrong_peak():
    a, x, y = synthetic()
    before = opts(fromX=0.4, toX=0.6, relationship="curve", segment="1")
    before["mode"] = "window"
    after = changed(before)
    old = a._dispatch("preview", dict(ids=[0], o=deepcopy(before)))
    wrong = a._dispatch("preview", dict(ids=[0], o=deepcopy(after)))
    assert old[-1]["metrics"][0]["Ep / V"] == pytest.approx(0.5)
    assert wrong[-1]["metrics"][0]["Ep / V"] == pytest.approx(0.5)  # actually original 0.30 V
    assert wrong[-1]["metrics"][0]["净峰电流 / A"] < old[-1]["metrics"][0]["净峰电流 / A"]
    rebased = a._dispatch("rebaseAnchors", dict(ids=[0], before=before, after=after))
    assert rebased["window"] == pytest.approx([0.6, 0.8])
    after["fromX"], after["toX"] = rebased["window"]
    right = a._dispatch("preview", dict(ids=[0], o=deepcopy(after)))
    assert right[-1]["metrics"][0]["Ep / V"] == pytest.approx(0.7)
    assert right[-1]["metrics"][0]["净峰电流 / A"] == pytest.approx(old[-1]["metrics"][0]["净峰电流 / A"])
    np.testing.assert_array_equal(a._items[0][1][1], x)
    np.testing.assert_array_equal(a._items[0][1][2], y)


def test_real_snapped_annotation_keeps_sample_through_reference_area_and_unit_change():
    a, x, y = synthetic()
    before = opts()
    _, _, _, _, labels, g = a._dispatch("preview", dict(ids=[0], o=deepcopy(before)))
    j = 50
    u = (x[j] - g["x"][0]) / np.ptp(g["x"])
    v = (y[j] * 1e6 - g["y"][0]) / np.ptp(g["y"])
    point = a._dispatch("point", dict(x=u, y=v, w=600, h=400))
    assert point[1:3] == [1, j + 1]
    mark = dict(text="Sample", color="#123456", x=point[3], y=point[4], point=point[1:3])
    before["paper"]["annotations"] = dict(
        labels=labels, items=[mark, dict(mark, text="Free", point=None)]
    )
    del before["paper"]["annotations"]["items"][1]["point"]
    after = changed(before)
    result = a._dispatch("rebaseAnchors", dict(ids=[0], before=before, after=after))
    migrated = result["annotations"]
    assert len(migrated["moved"]) == 1
    assert migrated["moved"][0]["index"] == 0
    new_mark = migrated["moved"][0]["mark"]
    assert new_mark["point"] == point[1:3]
    assert new_mark["x"] == pytest.approx(0.7)
    assert new_mark["y"] == pytest.approx(y[j] * 1000 / 0.5)
    after["paper"]["annotations"] = dict(labels=migrated["labels"], items=[new_mark])
    view = a._dispatch("preview", dict(ids=[0], o=deepcopy(after)))
    assert view[-1]["markBoxes"][0]["index"] == 0
    assert b"Sample" in chart(prepare(a._items, deepcopy(after)), "svg", after["paper"])
    assert before["paper"]["annotations"]["items"][0] == mark
    back = a._dispatch("rebaseAnchors", dict(ids=[0], before=after, after=before))
    assert back["annotations"]["moved"][0]["mark"]["x"] == pytest.approx(mark["x"])
    assert back["annotations"]["moved"][0]["mark"]["y"] == pytest.approx(mark["y"])


def test_already_rhe_coordinates_stay_exact_and_stale_marks_do_not_move():
    a, x, y = synthetic()
    before = opts()
    before["basis"] = "rhe"
    a._items[0][0].metadata = {"测量条件": {"basis": "rhe"}}
    first = a._dispatch("preview", dict(ids=[0], o=deepcopy(before)))
    before["paper"]["annotations"] = dict(
        labels=first[4],
        items=[
            dict(text="Center", x=x[50], y=y[50] * 1e6, point=[1, 51]),
            dict(text="Stale", x=x[50], y=2, point=[1, 51]),
        ],
    )
    after = dict(before, area="0.5", paper={"unit": "mA"})
    result = a._dispatch("rebaseAnchors", dict(ids=[0], before=before, after=after))
    marks = result["annotations"]["moved"]
    assert len(marks) == 1
    assert marks[0]["mark"]["x"] == x[50]
    assert marks[0]["mark"]["y"] == pytest.approx(y[50] * 1000 / 0.5)


def test_user_new_range_not_reinterpreted_and_ir_sign_change_maps_interpolated_endpoints():
    a, x, y = synthetic()
    before = opts(fromX=0.403, toX=0.597, relationship="curve", r="1000", currentSign="anodic")
    before["mode"] = "window"
    after = dict(before, currentSign="cathodic", fromX=0.405, toX=0.59)
    assert a._dispatch("rebaseAnchors", dict(ids=[0], before=before, after=after)) == {}
    after.update(fromX=before["fromX"], toX=before["toX"])
    mapped = a._dispatch("rebaseAnchors", dict(ids=[0], before=before, after=after))
    expected = np.interp([before["fromX"], before["toX"]], x - y * 1000, x + y * 1000)
    assert mapped["window"] == pytest.approx(expected)


def test_time_units_and_current_density_do_not_change_seconds_selection():
    a = Api()
    x = np.array([0, 60, 120, 180, 240], float)
    y = np.array([1, 2, 3, 4, 5], float) * 1e-6
    a._add([(TraceName("steady"), ("t", x, y, None))])
    before = opts(fromX=60, toX=180, relationship="curve")
    before["mode"] = "window"
    before["paper"]["timeUnit"] = "s"
    old = a._dispatch("preview", dict(ids=[0], o=deepcopy(before)))
    after = dict(before, area="0.5", paper={"unit": "mA", "timeUnit": "min"})
    rebased = a._dispatch("rebaseAnchors", dict(ids=[0], before=before, after=after))
    assert "window" not in rebased
    new = a._dispatch("preview", dict(ids=[0], o=after))
    assert new[-1]["timeAxis"]["unit"] == "min"
    assert new[-1]["metrics"][0]["时长 / s"] == 120
    assert new[-1]["metrics"][0]["区间电量 / C"] == pytest.approx(old[-1]["metrics"][0]["区间电量 / C"])


def test_different_transformed_endpoints_clear_common_window():
    a, x, y = synthetic()
    a._add([(TraceName("another"), ("E", x.copy(), 2 * y, None))])
    before = opts(fromX=0.45, toX=0.55, relationship="curve", r="1000", currentSign="anodic")
    before["mode"] = "window"
    after = dict(before, currentSign="cathodic")
    result = a._dispatch("rebaseAnchors", dict(ids=[0, 1], before=before, after=after))
    assert result == {"window": ["", ""], "windowCleared": True}
