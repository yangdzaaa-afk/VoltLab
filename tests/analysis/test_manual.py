import io
import json

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.analysis.peaks.manual_peak import mark
from voltlab.analysis.quantitation.report import responses
from voltlab.desktop.app import Api
from voltlab.formats.dataio import TraceName
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def sweep():
    x = np.arange(41, dtype=float) / 40
    y = 2.0e-6 * np.maximum(1 - abs(x - 0.5) * 4, 0)
    n = TraceName("sample.bin")
    n.technique = "CV"
    n.scan = 200.0
    return n, ("E", np.r_[x, x[-2::-1]], np.r_[y, -y[-2::-1]], None)


def config():
    marks = [
        dict(trace=0, segment=i, shape=shape, lines=[[0.1, 0, 0.9, 0]])
        for i, shape in enumerate(("gaussian", "diffusion"), 1)
    ]
    return dict(
        mode="manual",
        manualData=json.dumps(marks),
        shift=".23",
        manualCurve="0",
        manualSegment="2",
        paper=dict(unit="µA"),
    )


@pytest.mark.parametrize("sign", [1, -1])
@pytest.mark.parametrize("decreasing", [True, False])
def test_sign_endpoint_order_halfpoints_and_signed_area(sign, decreasing):
    x = np.arange(11)
    y = np.array([0, 0, 0, 2, 3, 4, 4, 2, 1, 0, 0]) * sign
    if decreasing:
        x = -x
    draw = [[x[-1], 0, 0, 0]]
    free = mark(x, y, "gaussian", draw)
    assert (free.apex, free.half, free.other) == (5, 3, 7)
    assert free.height == sign * 4 and free.area == sign * 16
    diff = mark(x, y, "diffusion", draw)
    assert diff.area == sign * 9 and diff.other is None


def test_drag_y_controls_baseline_and_fwhm():
    n, (_, x, y, _) = sweep()
    m = mark(x[:40], y[:40], "gaussian", [[0.1, 3.0e-7, 0.9, 3.0e-7]])
    assert m.height == pytest.approx(1.7e-6)
    assert m.base == pytest.approx(3.0e-7)
    with pytest.raises(ValueError, match="10 个采样间隔"):
        mark(x[:40], y[:40], "gaussian", [[0.1, 0, 0.3, 0]])


def test_dual_tangent_wave_and_undefined_regions():
    x = np.arange(31) / 30.0
    y = 1 / (1 + np.exp(-(x - 0.5) * 20))
    m = mark(x, y, "sigmoid", [[1, 1, 0.8, 1], [0.2, 0, 0.1, 0]])
    assert m.apex == 15 and m.height == 1 and m.area is None
    with pytest.raises(ValueError, match="重叠"):
        mark(x, y, "sigmoid", [[0, 0, 0.6, 0], [0.5, 1, 0.9, 1]])
    with pytest.raises(ValueError, match="之间"):
        mark(x, y, "sigmoid", [[0, 1, 0.1, 1], [0.6, 2, 0.9, 2]])


def test_current_area_rate_and_transfer():
    o = config()
    data = prepare([sweep()], o)
    metrics = [m for _, m in data[1].metrics]
    assert metrics[0]["Ep / V"] == pytest.approx(0.73)
    assert metrics[0]["净峰高 / µA"] == pytest.approx(2.0)
    assert metrics[1]["ip / A"] == pytest.approx(-2.0e-6)
    assert metrics[0]["净电量 / C"] == pytest.approx(2.5e-6)
    assert metrics[1]["净电量 / C"] == pytest.approx(-1.375e-6)
    assert frame(data, o)[-1]["hand"]["results"][1]["through"] == 77
    scaled = prepare([sweep()], dict(o, area=".2", shift=".42"))
    assert scaled[1].metrics[0][1]["净峰高 / µA cm⁻²"] == pytest.approx(10.0)
    assert scaled[1].metrics[0][1]["Ep / V"] == pytest.approx(0.92)
    assert scaled[1].metrics[1][1]["净电量 / C"] == metrics[1]["净电量 / C"]
    for field, vals in [
        ("current", [2.0, -2.0]),
        ("charge", [2.5e-6, -1.375e-6]),
        ("area", [5e-7, -2.75e-7]),
    ]:
        out = responses([sweep()], o, dict(field=field, absolute=False))
        assert [v["y"] for v in out["rows"][0]["choices"]] == pytest.approx(vals)


def test_draft_can_preview_but_not_export_and_prefix_waits():
    o = config()
    data = json.loads(o["manualData"])
    data[0]["through"] = 37
    data[1]["shape"] = "sigmoid"
    o["manualData"] = json.dumps(data)
    a = Api()
    a._add([sweep()])
    meta = a._dispatch("preview", dict(ids=[0], o=dict(o, limit=30)))[-1]
    assert not meta["metrics"] and "37 点" in meta["warning"]
    with pytest.raises(ValueError, match="另一侧"):
        prepare([sweep()], o, False)


def test_session_and_sheet(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    a = Api()
    a._add([sweep()])
    p = dict(ids=[0], o=config())
    file = a._dispatch("snapshot", p)
    items, o, state = sessions.load(tmp_path / file)
    result = prepare(items, o)
    assert state == "complete" and o["manualData"] == config()["manualData"]
    o["long"] = "a" * 15000 + "=" + "b" * 30000
    data = load_workbook(io.BytesIO(book(result, items, o)))
    values = list(data["手动画线"].values)
    assert len(values) == 3 and "基线 1 端点 1 / A" in values[0]
    assert values[1][values[0].index("Ep / V")] == pytest.approx(0.73)
    contents = "".join(r[1] for r in data["分析记录"].values if r[0] in ("参数", "续"))
    assert json.loads(contents)["long"] == o["long"]
