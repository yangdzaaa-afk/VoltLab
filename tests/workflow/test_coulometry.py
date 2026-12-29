"""Time-dependent analysis uses only the visible, original data."""

import numpy as np
import pytest

from voltlab.data import TraceName
from voltlab.desktop.app import Api
from voltlab.reporting.paper import chart
from voltlab.workflow import sessions, worklist
from voltlab.workflow.pipeline import portion, prepare


def sample(method="BE", column="原表电量 / C"):
    name = TraceName("run")
    name.technique = method
    x = np.arange(1, 6) * 0.5
    y = np.array([8, -4, 2, -1, 0]) * 1e-6
    q = np.array([4.2, 2.2, 3.2, 2.7, 2.7]) * 1e-6
    name.source = {column: q} if column else {}
    return [(name, ("t", x, y, None))]


@pytest.mark.parametrize(
    "method,column", [("i-t", "接收累积电量 / C"), ("CA", "接收累积电量 / C"), ("BE", "原表电量 / C")]
)
def test_received_charge_keeps_its_sign_and_units(method, column):
    items = sample(method, column)
    name, (_, _, y, _) = items[0]
    name.metadata = {"电量方向": "标定前原符号"}
    expected = name.source[column].copy()
    o = dict(mode="chargeTime", area=7, currentSign="cathodic")
    labels, rows, notes = prepare(portion(items, 60), o)
    assert labels == ("Time (s)", "Charge (µC)")
    np.testing.assert_allclose(rows[0][2], [4.2, 2.2, 3.2])
    assert "3.2 µC" in notes[0] and "标定前原符号" in notes[0]
    assert np.array_equal(name.source[column], expected)
    assert np.array_equal(y, sample()[0][1][2])
    assert "chargeTime" in worklist.allowed(items[0])
    assert ("currentRatio" in worklist.allowed(items[0])) == (method != "CA")


def test_intervals_and_unsampled_leading_time_are_distinct():
    items = sample(column=None)
    o = dict(mode="chargeTime", paper=dict(chargeUnit="µC"))
    _, rows, notes = prepare(items, o)
    np.testing.assert_allclose(rows[0][2], [4, 2, 3, 2.5, 2.5])
    assert "含首个采样间隔" in notes[0]
    items[0][1][1][:] = [10, 11, 13, 17, 18]
    _, rows, notes = prepare(items, o)
    np.testing.assert_allclose(rows[0][2], [0, 2, 0, 2, 1.5], atol=1e-12)
    assert "从 10 s 起做梯形积分" in notes[0]
    items[0][1][1][3] = 13
    with pytest.raises(ValueError, match="严格递增"):
        prepare(items, o)


def test_real_sample_position_and_replay_do_not_use_future_data():
    items = sample()
    o = dict(mode="currentRatio", reviewRatio="25", area=12)
    labels, rows, notes = prepare(portion(items, 60), o)
    assert rows.ratio_hits == [] and "未低于" in notes[0]
    out = prepare(items, o)
    labels, rows, notes = out
    assert labels == ("Time (s)", "|I / I₁| (%)")
    np.testing.assert_equal(rows[0][2], [100, 50, 25, 12.5, 0])
    assert rows.ratio_hits == [(0, 4, 2.0, 12.5)]
    assert "初始电流 8 µA" in notes[0] and "第 4 点" in notes[0]
    geometry = {}
    image = chart(out, "svg", geometry=geometry)
    assert geometry["ratioThreshold"] == 25 and geometry["ratioHits"] == rows.ratio_hits
    assert b"stroke-dasharray" in image
    assert "首次低于" not in prepare(items, dict(o, reviewRatio="0"))[2][0]


@pytest.mark.parametrize(
    "options,method",
    [
        ({"mode": "chargeTime", "recipe": [{"op": "any"}]}, "BE"),
        ({"mode": "currentRatio"}, "CA"),
        ({"mode": "currentRatio", "reviewRatio": "101"}, "i-t"),
        ({"mode": "currentRatio", "reviewRatio": "nan"}, "i-t"),
        ({"mode": "chargeTime"}, "DPA"),
    ],
)
def test_unsupported_combinations(options, method):
    with pytest.raises(ValueError):
        prepare(sample(method), options)


def test_zero_first_current_does_not_hide_charge():
    items = sample()
    items[0][1][2][0] = 0
    with pytest.raises(ValueError, match="初始电流为零"):
        prepare(items, dict(mode="currentRatio"))
    assert prepare(items, dict(mode="chargeTime"))[1][0][2][-1] == pytest.approx(2.7)


def test_review_round_trip_preserves_paired_column_and_marker(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    api = Api()
    api._add(sample())
    o = dict(mode="currentRatio", reviewRatio="25", paper={}, limit=100)
    record = api._dispatch("snapshot", dict(ids=[0], o=o))
    api._dispatch("clear", None)
    (_, ids), opts, state = api._dispatch("restore", record)
    assert ids == [0] and state == "complete"
    assert prepare(api._items, opts)[1].ratio_hits == [(0, 4, 2.0, 12.5)]
    np.testing.assert_allclose(
        prepare(api._items, dict(mode="chargeTime"))[1][0][2], [4.2, 2.2, 3.2, 2.7, 2.7]
    )
