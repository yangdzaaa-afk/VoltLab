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
