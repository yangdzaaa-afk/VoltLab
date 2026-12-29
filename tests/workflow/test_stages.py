"""Potential-step analysis uses the programmed boundaries and recorded samples only."""

from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.data import TraceName
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import portion, prepare
from voltlab.workflow.stages import statistics


def pair(method):
    name = TraceName("两段.bin")
    name.technique = method
    name.metadata = {"每段点数": 5, "阶跃序列 / V vs. Ref.": [-0.1, 0.5], "采样间隔 / s": 0.05}
    x = np.arange(1, 11) * 0.05
    current = np.asarray([10, 8, 6, 4, 2, -12, -9, -6, -4, -2]) * 1e-6
    kind = "t" if method == "CA" else "C"
    return [(name, (kind, x, current if kind == "t" else np.cumsum(current * 0.05), None))]


@pytest.mark.parametrize("method", ["CA", "CC"])
def test_step_charge_polarity_and_rhe(method):
    items = pair(method)
    opts = dict(mode="raw", stageTail="50", ref=dict(kind="total", offset=".25"), area="2", paper={})
    data = prepare(items, opts)
    s = data.stages
    assert s["unit"] == "V vs. RHE" and s["estimated"] == (method == "CC")
    a, b = s["rows"]
    assert a["level"] == pytest.approx(0.15) and b["level"] == pytest.approx(0.75)
    assert a["mean"] == pytest.approx(6.0) and b["mean"] == pytest.approx(-6.6)
    assert a["tailCount"] == 3
    assert a["tail"] == pytest.approx(4.0) and b["tail"] == pytest.approx(-4.0)
    assert b["sigma"] == (pytest.approx(2.0) if method == "CA" else None)
    assert a["charge"] == pytest.approx(1.5) and b["charge"] == pytest.approx(-1.65)
    assert b["first"] == 6 and b["last"] == 10 and b["n"] == 5
    # Zoom follows the plotted dimension and units; step data stays in µA and µC.
    geom = frame(data, opts)[-1]
    for row in geom["stages"]["rows"]:
        lo, hi = row["zoomY"]
        y = data[1][0][2][row["first"] - 1 : row["last"]]
        assert lo <= min(y) <= max(y) <= hi and lo < hi
    assert "zoomY" not in s["rows"][0]
    if method == "CA":
        assert "首末点间梯形积分" in data[2][0]
        q = prepare(items, dict(opts, mode="chargeTime"))
        assert q.stages == s
    with BytesIO(book(data, items, opts)) as content:
        wb = load_workbook(content, read_only=True)
        try:
            sheet = list(wb["分段响应"].values)
            assert sheet[0][7:10] == (50, "RHE 偏移 / V", 0.25)
            assert sheet[3][11] == "设定 / V vs. RHE"
            assert sheet[5][13:18] == pytest.approx((0.5, -6.6, -1.65, 3, -4.0))
            assert len(list(wb["原始1"].values)) == 12
        finally:
            wb.close()


def test_partial_tail_omitted_invalid_segments_ignored_and_bookmarks_keep_options(tmp_path):
    items = pair("CA")
    config = dict(mode="raw", stageTail="10")
    partial = portion(items, 90)
    report = prepare(partial, config, True)
    assert report.stages["complete"] == 1
    assert report.stages["unit"] == "V vs. Ref."
    a, b = report.stages["rows"]
    assert b["n"] == 4 and not b["complete"] and b["tail"] is None and b["tailCount"] is None
    assert a["tailCount"] == 1 and a["sigma"] is None and a["tail"] == pytest.approx(2.0)
    assert b["charge"] == pytest.approx(-1.55)
    run = sessions.Session(items, config, 1, tmp_path)
    run.save_analysis()
    traces, options, state = sessions.load(run.path)
    assert state == "complete" and prepare(traces, options).stages == prepare(items, config).stages
    assert statistics(items + items, config) is None
    assert statistics(items, dict(mode="window")) is None
    assert statistics(items, dict(recipe=[{}])) is None
    with pytest.raises(ValueError, match="比例"):
        statistics(items, dict(stageTail="0"))
    name, (_, x, y, _) = items[0]
    x[4] += 0.005
    assert statistics(items, config) is None
    x[4] -= 0.005
    name.metadata["每段点数"] = 3
    assert statistics(items, config) is None


def test_same_step_potential_at_cycle_boundary_and_overflow():
    name = TraceName("阶跃")
    name.technique = "STEP"
    name.metadata = {
        "内置电阻": True,
        "各段点数": [2, 1, 2],
        "阶跃序列 / mV": [0, 5, 0],
        "循环次数": 2,
        "采样间隔 / s": 0.1,
        "各段时长 / ms": [200, 100, 200],
    }
    i = np.arange(1, 11) * 1e-6
    name.source = {
        "接收累积电量 / C": np.cumsum(i * 0.1),
        "循环号": np.repeat([1, 2], 5),
        "阶跃号": np.tile([1, 1, 2, 3, 3], 2),
        "名义阶跃电位 / V": np.tile([0, 0, 0.005, 0, 0], 2),
        "溢出标志": np.asarray([0, 0, 0, 0, 1, 0, 0, 0, 0, 0]),
    }
    rows = [(name, ("t", np.arange(1, 11) * 0.1, i, None))]
    s = statistics(rows, dict(stageTail="100", ref=dict(kind="total", offset=1.8)))
    assert s["unit"] == "mV" and s["shift"] is None and s["groups"] == 6
    a, b = s["rows"][2:4]
    assert a["invalid"] and a["mean"] is None and a["charge"] is None and a["tail"] is None
    assert a["cycle"] == 1 and b["cycle"] == 2
    assert b["level"] == 0 and b["charge"] == pytest.approx(1.3)
    assert b["mean"] == pytest.approx(6.5) and b["tail"] == b["mean"]
    name.source["阶跃号"][3] = 2
    assert statistics(rows, {}) is None
