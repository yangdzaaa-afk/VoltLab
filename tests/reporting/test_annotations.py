"""Figure tags are local to a measurement, unit system and data point."""

import xml.etree.ElementTree as ET
from copy import deepcopy

import numpy as np
import pytest

from voltlab.desktop.app import Api
from voltlab.reporting import annotations, appearance
from voltlab.reporting.paper import chart
from voltlab.workflow import sessions

LABELS = ("Potential (V vs. RHE)", "Current (µA)")


def settings(**custom):
    item = dict(text="Sample-A", color="#1f405f", x=0.2, y=3.0, dx=0.17, dy=0.1)
    item.update(custom)
    return dict(annotations=dict(labels=list(LABELS), items=[item]))


def series(length=4):
    return (
        LABELS,
        [
            (
                "demo",
                np.array([0.1, 0.2, 0.3, 0.4])[:length],
                np.array([2.0, 3.0, 2.0, 1.0])[:length],
                None,
            )
        ],
        [],
    )


def test_three_formats_have_same_positions_and_do_not_modify_data_or_defaults():
    cfg = settings(text="峰位 β  $ 1", point=[1, 2])
    original = deepcopy(cfg)
    data = series()
    reference = None
    for fmt, magic in [("svg", b"<svg"), ("pdf", b"%PDF"), ("png", b"PNG")]:
        geom = {}
        out = chart(data, fmt, cfg, geometry=geom)
        assert magic in out[:512]
        if reference is None:
            reference = geom["markBoxes"]
        else:
            assert reference == geom["markBoxes"]
        assert reference[0]["x"] == pytest.approx(reference[0]["u"] + 0.17)
    assert original == cfg
    assert not appearance.preferences(cfg)
    assert np.array_equal(data[1][0][2], [2.0, 3.0, 2.0, 1.0])


def test_plot_zoom_and_axis_reversal_preserve_anchor_and_keep_text_inside():
    geom = {}
    cfg = settings(dx=1.0, dy=1.0) | dict(
        xmin=".1", xmax=".5", ymin="0", ymax="5", xOrder="reverse", yOrder="reverse"
    )
    chart(series(), "svg", cfg, geometry=geom)
    mark = geom["markBoxes"][0]
    assert mark["u"] == pytest.approx(0.75)
    assert mark["v"] == pytest.approx(0.4)
    assert mark["x"] + mark["w"] / 2 <= 1
    assert mark["y"] + mark["h"] / 2 <= 1
    chart(series(), "svg", cfg | dict(xmin=".21"), geometry=geom)
    assert not geom["markBoxes"]


def test_log_frequency_and_axis_guard():
    labels = ("Frequency (Hz)", "Z (Ω)")
    result = (labels, [("a", np.array([1.0, 10.0, 100.0]), np.array([1.0, 3.0, 9.0]), None)], [])
    cfg = settings(x=10, dx=0, dy=0) | dict(xmin="1", xmax="100", xOrder="reverse")
    g = {}
    assert b"Sample-A" not in chart(result, "svg", cfg, geometry=g)
    assert g["annotationsHidden"]
    cfg["annotations"]["labels"] = labels
    g = {}
    chart(result, "svg", cfg, geometry=g)
    assert g["markBoxes"][0]["u"] == pytest.approx(0.5)


def test_do_not_preempt_the_replay_or_point_to_a_recalculated_peak():
    cfg = settings(point=[1, 2])
    geom = {}
    result = series(1)
    assert b"Sample-A" not in chart(result, "svg", cfg, geometry=geom)
    assert geom["waitingMarks"] == [0] and not geom["markBoxes"]
    assert b"Sample-A" in chart(series(2), "svg", cfg)
    changed = series()
    changed[1][0][2][1] = 4.0
    assert b"Sample-A" not in chart(changed, "svg", cfg)
    assert b"Sample-A" in chart(changed, "svg", settings())


@pytest.mark.parametrize(
    "change",
    [
        dict(text=""),
        dict(text="x\n"),
        dict(text="1" * 61),
        dict(size=0),
        dict(size=33),
        dict(color="red"),
        dict(color="#abc"),
        dict(x=float("inf")),
        dict(y=float("nan")),
        dict(dx=1.1),
        dict(dy=True),
        dict(point=[1, 0]),
        dict(point=[1, 2, 3]),
        dict(point=True),
        dict(point=[1, False]),
    ],
)
def test_bad_input(change):
    with pytest.raises(ValueError):
        annotations.parse(settings(**change)["annotations"])


def test_treat_labels_as_text_and_limit_layer_size():
    cfg = settings(text="<script>alert(0)</script>")
    root = ET.fromstring(chart(series(), "svg", cfg))
    assert not [node for node in root.iter() if node.tag.endswith("script")]
    layer = cfg["annotations"]
    layer["items"] *= 33
    with pytest.raises(ValueError):
        annotations.parse(layer)


def test_history_round_trip(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    a = Api()
    a._add(
        [("demo", ("E", np.array([0.1, 0.2, 0.3, 0.4]), np.array([2.0, 3.0, 2.0, 1.0]) * 1.0e-6, None))]
    )
    p = dict(ids=[0], o=dict(mode="raw", shift="0", paper={"unit": "µA"}))
    first = a._dispatch("preview", p)
    layer = settings(point=[1, 2])["annotations"]
    layer["labels"] = first[4]
    p["o"]["paper"]["annotations"] = layer
    assert a._dispatch("preview", p)[-1]["markBoxes"]
    name = a._dispatch("snapshot", p)
    a._dispatch("clear", None)
    (_, ids), opts, _ = a._dispatch("restore", name)
    assert opts["paper"]["annotations"]["items"] == layer["items"]
    assert a._dispatch("preview", dict(ids=ids, o=opts))[-1]["markBoxes"]
