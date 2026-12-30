import base64
import io
import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from voltlab.desktop.app import Api
from voltlab.reporting import appearance
from voltlab.reporting.paper import chart
from voltlab.workflow import sessions


def data():
    return (
        ("x", "y"),
        [(n, np.arange(10.0), np.arange(10.0), None) for n in ("a.bin", "b.bin", "a.bin")],
        [],
    )


def test_legend_edits_follow_file_names_and_preserve_values():
    edits = [
        dict(name="a.bin", alias="sample A", color="#8154ca", line="dotted"),
        dict(name="a.bin", which=1, alias="other", line="none", marker="diamond"),
        dict(name="absent.bin", alias="unused"),
    ]
    g = {}
    d = data()
    out = chart(
        d,
        "svg",
        dict(
            series=json.dumps(edits),
            xOrder="reverse",
            yOrder="reverse",
            xLabel="potential",
            chartTitle="Comparison",
            grid="both",
        ),
        geometry=g,
    )
    assert g["x"][0] > g["x"][1] and g["y"][0] > g["y"][1]
    assert g["colors"][0] == "#8154ca" and g["colors"][1] != "#8154ca"
    assert [t["label"] for t in g["traces"]] == ["sample A", "b", "other"]
    assert b"other" in out and b"potential" in out and b"sample A" in out
    assert b"unused" not in out and d[1][0][0] == "a.bin"
    assert np.array_equal(d[1][0][1], np.arange(10.0))


@pytest.mark.parametrize(
    "bad",
    [
        dict(line="none"),
        dict(color="transparent"),
        dict(alias="X" * 37),
        dict(line="n/a"),
        dict(marker="xkcd"),
    ],
)
def test_invalid_curves(bad):
    with pytest.raises(ValueError):
        appearance.custom([dict(name="a", **bad)])


def test_saved_preferences_never_import_data_or_axis_limits(monkeypatch, tmp_path):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    a = Api()
    assert a._dispatch("readPlotStyle", None) == {}
    settings = dict(
        layout="double",
        legendPos="upper right",
        cursorMode="free",
        grid="both",
        lineWidth="4",
        fontScale="0.85",
        fontFace="Arial",
        points="off",
    )
    a._dispatch(
        "savePlotStyle",
        dict(
            settings,
            xmin="42",
            series="[]",
            rangeX="E",
            xOrder="reverse",
            yLabel="y",
            chartTitle="private",
        ),
    )
    assert Api()._dispatch("readPlotStyle", None) == settings
    assert b"private" not in next(tmp_path.glob("*.json")).read_bytes()
    assert chart(data(), "pdf", settings).startswith(b"%PDF")
    with pytest.raises(ValueError):
        a._dispatch("savePlotStyle", dict(fontScale="nan"))
    assert a._dispatch("readPlotStyle", None) == settings


def test_clipboard_fallback_does_not_touch_real_clipboard(monkeypatch):
    buf = io.BytesIO()
    Image.new("RGB", (140, 100), "white").save(buf, "PNG")
    data = base64.b64encode(buf.getvalue()).decode()
    actions = []
    monkeypatch.setitem(
        sys.modules,
        "win32clipboard",
        SimpleNamespace(
            OpenClipboard=lambda: actions.append("open"),
            EmptyClipboard=lambda: actions.append("clear"),
            CloseClipboard=lambda: actions.append("close"),
            CF_DIB=8,
            SetClipboardData=lambda n, d: actions.append((n, d[:12])),
        ),
    )
    Api()._dispatch("plotClipboard", data)
    assert actions[2][1] == b"\x28\0\0\0\x8c\0\0\0\x64\0\0\0"
    assert actions[0:2] == ["open", "clear"] and actions[-1] == "close"
    with pytest.raises((OSError, ValueError)):
        Api()._dispatch("plotClipboard", "not.an.image")
    assert len(actions) == 4


def test_repeated_ddpa_phases_use_dashes_without_shifting_either_trace():
    from voltlab.data import TraceName

    rows = []
    for j in range(4):
        name = TraceName(f"internal current {j + 1}")
        name.technique = "DDPA"
        name.metadata = {
            "开始时间": "same",
            "内置电阻": True,
            "电位序列 / mV": [0, 10, -10, 0, -10, 10],
            "采样步骤": [2, 3, 5, 6],
            "通道": f"通道 {j + 1}",
        }
        rows.append((name, np.arange(20.0), np.full(20, 10.0 if j in (0, 3) else -10.0), None))
    data = (("Time (s)", "Current (µA)"), rows, [])
    g = {}
    out = chart(data, "svg", geometry=g)
    assert [r["automatic"] for r in g["traces"]] == ["", "", "dashed", "dashed"]
    assert "(-10 mV)" in g["traces"][2]["label"]
    assert b"stroke-dasharray" in out
    np.testing.assert_array_equal(rows[0][2], rows[3][2])
    rows[0][0].metadata["开始时间"] = "another"
    out = chart(data, "svg", geometry=g)
    assert not any(r["automatic"] for r in g["traces"])


@pytest.mark.parametrize("count", [2, 8])
def test_named_cvs_keep_distinct_complete_legend_text_and_fit_inside_page(monkeypatch, count):
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    from voltlab.data import TraceName

    stems = [f"CuAg-catalyst-long-identical-prefix-sample-{i + 1:02}" for i in range(count)]
    names = []
    for i, stem in enumerate(stems):
        rate = (i + 1) * 20
        name = TraceName(stem + ".csv")
        name.technique, name.scan = "CV", rate
        names.append(name)
    rows = [(n, np.arange(5.0), np.arange(5.0), None) for n in names]
    result = (("Potential (V, raw ref)", "Current (A)"), rows, [])
    found = []
    original = appearance.legend

    def record(ax, *args):
        original(ax, *args)
        found.append(ax)

    monkeypatch.setattr(appearance, "legend", record)
    geo = {}
    svg = chart(result, "svg", geometry=geo)
    assert svg.startswith(b"<?xml")
    assert [t["defaultLabel"] for t in geo["traces"]] == stems
    assert [t["label"] for t in geo["traces"]] == stems
    ax = found[0]
    legend = ax.get_legend()
    labels = [t.get_text() for t in legend.get_texts()]
    assert [s.replace("\n", "") for s in labels] == stems
    assert all("\n" in s for s in labels)
    for label in labels:
        for line in label.splitlines():
            assert line.encode() in svg
    # Check actual rendered font/legend geometry, not just guessed character counts.
    fig = ax.figure
    renderer = FigureCanvasAgg(fig)
    renderer.draw()
    extent = legend.get_window_extent(renderer.get_renderer())
    assert extent.x0 >= ax.bbox.x0 and extent.y0 >= ax.bbox.y0
    assert extent.x1 <= ax.bbox.x1 and extent.y1 <= ax.bbox.y1
    assert extent.x0 >= fig.bbox.x0 and extent.y0 >= fig.bbox.y0
    assert extent.x1 <= fig.bbox.x1 and extent.y1 <= fig.bbox.y1
    assert [str(n) for n in names] == [s + ".csv" for s in stems]


def test_default_method_numbering_preserves_named_files_channels_and_duplicates():
    from voltlab.data import TraceName

    specs = [
        ("", "CV"),
        ("未命名", "CV"),
        ("untitled", "LSV"),
        ("i-t", "i-t"),
        ("CV-1.bin", "CV"),
        ("CV.csv", "CV"),
        ("foo.bin", "CV"),
        ("foo.txt", "CV"),
        (r"C:\\test-folder\\sample.bin · 正向", "SWV"),
        ("_sample.csv", "LSV"),
        ("", None),
        ("CV · 内置电阻 13-01-00", "CV"),
    ]
    rows = []
    for title, method in specs:
        name = TraceName(title)
        name.technique = method
        rows.append((name, np.arange(3.0), np.arange(3.0), None))
    result = appearance.traces({}, rows, ["red"] * len(rows))
    assert [item["defaultLabel"] for item in result] == [
        "CV-2",
        "CV-3",
        "LSV-1",
        "i-t-1",
        "CV-1",
        "CV",
        "foo",
        "foo (2)",
        "sample · 正向",
        "_sample",
        "Curve-1",
        "CV · 内置电阻 13-01-00",
    ]
    assert result[9]["label"] == "\u200b_sample"
    assert [item["name"] for item in result] == [item[0] for item in specs]


def test_optional_rate_preset_and_alias_roundtrip_to_history(monkeypatch, tmp_path):
    from voltlab.data import TraceName
    from voltlab.workflow.pipeline import prepare

    monkeypatch.setattr(sessions, "home", lambda: tmp_path / "history")
    api = Api()
    settings = dict(layout="double", lineWidth="3", fontScale="0.85", legend="on", legendLabels="rate")
    assert api._dispatch("savePlotStyle", settings) == settings
    assert Api()._dispatch("readPlotStyle", None) == settings
    with pytest.raises(ValueError):
        api._dispatch("savePlotStyle", dict(legendLabels="unknown"))
    names = []
    for filename, speed in [("sample-A.csv", 20.0), ("sample-B.csv", 50.0), ("other.csv", None)]:
        n = TraceName(filename)
        n.technique, n.scan = "CV", speed
        names.append(n)
    raw = [(n, ("E", np.linspace(0.0, 1.0, 5), np.linspace(1e-6, 2e-6, 5), None)) for n in names]
    profile = dict(settings, series=[dict(name="sample-B.csv", alias="50 mV/s control")])
    o = dict(mode="raw", basis="original", paper=profile)
    result = prepare(raw, o)
    geom = {}
    chart(result, "svg", profile, geometry=geom)
    assert [r["label"] for r in geom["traces"]] == ["20 mV/s", "50 mV/s control", "other"]
    # The project stores the user's presentation choices separately from arrays.
    run = sessions.Session(raw, o, 1.0, folder=tmp_path)
    run.save_analysis()
    data, saved, state = sessions.load(run.path)
    assert state == "complete" and saved["paper"]["legendLabels"] == "rate"
    restored = {}
    chart(prepare(data, saved), "svg", saved["paper"], geometry=restored)
    assert [r["label"] for r in restored["traces"]] == [r["label"] for r in geom["traces"]]
    for (name, x), (original, y) in zip(data, raw, strict=True):
        assert str(name) == str(original) and name.scan == original.scan
        np.testing.assert_array_equal(x[1], y[1])
        np.testing.assert_array_equal(x[2], y[2])
