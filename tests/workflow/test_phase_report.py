"""Numeric integrity of asynchronous analysis, plotting and export."""

from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.acquisition.test_phase_trial import read, source
from voltlab.analysis import processing
from voltlab.analysis.peaks import autopeak
from voltlab.data import phases
from voltlab.data.reference import reference
from voltlab.reporting import appearance
from voltlab.reporting.paper import chart
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import portion, prepare


def opts(z, **kw):
    return dict(dict(mode="raw", basis="raw", ref=z.design["ref"], paper={}), **kw)


def cp(**kw):
    return source(**dict(dict(lowT=0.3, highT=0.6, segments=3, anTime=0.4, cathTime=0.5), **kw))


@pytest.mark.parametrize("index,expected", [(0, [5, 9]), (1, [3, 9])])
def test_only_the_drawn_line_has_nan_gaps(monkeypatch, index, expected):
    z = cp()
    item = read(z)[index]
    name, (_, x, y, _) = item
    assert phases.breaks(name, x).tolist() == expected
    design = opts(z)
    result = prepare([item], design)
    assert np.isfinite(result[1][0][1]).all()
    assert result.stages["complete"] == 3 and result.stages["groups"] == 3
    if index == 0:
        assert result[0][1] == "Potential (V vs. RHE)"
        assert [r["end"] for r in result.stages["rows"]] == pytest.approx([0, 0.8, 0], abs=1e-6)
        assert all(r["charge"] is None for r in result.stages["rows"])
        change = prepare([item], opts(z, ref=dict(kind="total", offset="0.3")))
        assert change.stages["rows"][0]["end"] == pytest.approx(y[4] + 0.3)
    else:
        assert [r["level"] for r in result.stages["rows"]] == pytest.approx([0, 0.8, 0], abs=1e-6)
        charges = [np.trapezoid(y[p], x[p]) for p in (slice(0, 3), slice(3, 9), slice(9, 12))]
        assert [r["charge"] for r in result.stages["rows"]] == pytest.approx(np.array(charges) * 1e6)
        assert phases.integrate(name, x, y) == pytest.approx(sum(charges))
        assert phases.integrate(name, x, y) != pytest.approx(np.trapezoid(y, x))
    calls = []
    draw = appearance.draw_line

    def observe(ax, a, b, *args):
        calls.append((a, b))
        return draw(ax, a, b, *args)

    monkeypatch.setattr(appearance, "draw_line", observe)
    assert b"<svg" in chart(result, "svg")
    assert len(calls) == 1
    a, b = calls[0]
    assert np.flatnonzero(np.isnan(a)).tolist() == [expected[0], expected[1] + 1]
    assert np.array_equal(np.isnan(a), np.isnan(b))
    assert np.array_equal(a[np.isfinite(a)], x)
    assert np.isfinite(y).all()
    assert all(np.isfinite(u).all() for u in result[1][0][1:3])


def test_window_does_not_interpolate_a_missing_interval():
    z = cp()
    item = read(z)[1]
    name, (_, x, y, _) = item
    for i, j in [(1, 4), (2, 3), (8, 9)]:
        o = opts(z, mode="window", fromX=x[i], toX=x[j])
        with pytest.raises(ValueError, match="未采样"):
            prepare([item], o)
        preview = prepare([item], o, preview=True)
        assert not preview[1].metrics and "未采样" in preview[1].warning
    good = prepare([item], opts(z, mode="window", fromX=x[3], toX=x[8]))
    assert good[1].metrics[0][1]["区间电量 / C"] == pytest.approx(np.trapezoid(y[3:9], x[3:9]))
    assert len(phases.sections(name, x[3:9])) == 1


def test_peak_finding_and_preprocessing_never_cross_holds(monkeypatch):
    z = cp(lowT=2, highT=3)
    item = read(z)[1]
    name, (_, x, y, _) = item
    seen = []
    detect = autopeak.detect_time

    def observe(t, i, *args):
        seen.append((len(t), t[0], t[-1]))
        return detect(t, i, *args)

    monkeypatch.setattr(autopeak, "detect_time", observe)
    prepare([item], opts(z, mode="autopeak"))
    assert [a[0] for a in seen] == [20, 30, 20]
    assert all(a[2] < b[1] for a, b in zip(seen, seen[1:]))
    data = processing.derive([item], opts(z, recipe=[dict(op="smooth", points=5)]))[0][1]
    assert len(data[1]) == len(x)
    assert len(phases.sections(name, data[1])) == 3
    avg = processing.derive([item, item], opts(z, recipe=[dict(op="mean")]))[0]
    assert len(phases.sections(avg[0], avg[1][1])) == 3


def test_every_lone_point_is_drawn_and_no_charge_is_assumed():
    z = cp(lowT=0.1, highT=0.1)
    item = read(z)[1]
    result = prepare([item], opts(z))
    assert "未积分" in result[2][0]
    assert [a["charge"] for a in result.stages["rows"]] == [None] * 3
    assert b"<svg" in chart(result, "svg")


def test_long_report_pages_keep_channel_clock_and_independent_timing():
    z = cp(segments=1203, lowT=0, highT=0.2, initial="a")
    items = read(z)
    result = prepare([items[1]], opts(z), preview=True)
    summary = result.stages
    assert summary["complete"] == summary["groups"] == 602
    assert len(summary["rows"]) == 6 and summary["rows"][-1]["step"] == 1203
    assert [r["step"] for r in summary.page(99, 101)] == [199, 201]
    partial = prepare(portion([items[1]], 25), opts(z), preview=True)
    assert partial.stages["received"] < summary["received"]
    assert partial.stages["rows"][-1]["n"] == 1
    assert partial.stages["rows"][-1]["charge"] is None
    assert partial.stages["rows"][-1]["complete"] is False


@pytest.mark.parametrize("channel", [0, 1])
def test_psa_voltage_and_charge_agree_with_workbook(channel):
    z = source("psa")
    item = read(z)[channel]
    name, (kind, x, y, _) = item
    o = opts(z)
    result = prepare([item], o)
    report = result.stages
    row = report["rows"][0]
    assert row["complete"] and row["last"] == len(x)
    if kind == "t":
        q = np.trapezoid(y, x) * 1e6
        assert report["native"] == pytest.approx(name.source["原厂监测电量 / C"][-1] * 1e6)
        assert row["charge"] == pytest.approx(q) and row["charge"] != pytest.approx(report["native"])
        assert row["level"] == pytest.approx(0.2, abs=1e-6)
    else:
        assert row["totalTime"] == pytest.approx(92) and row["t1"] == pytest.approx(60)
        assert row["end"] == pytest.approx(y[-1] + reference(o["ref"]))
    wb = load_workbook(BytesIO(book(result, [item], o)), read_only=True)
    try:
        ws = wb["分时响应"]
        assert ws["B1"].value == "PSA" and ws["D1"].value == name.metadata["通道"]
        assert ws["K5"].value == pytest.approx(row["end"])
        if kind == "t":
            assert ws["L5"].value == pytest.approx(row["charge"])
            assert ws["D3"].value == pytest.approx(report["native"])
        else:
            assert ws["L5"].value is None
    finally:
        wb.close()


def test_reusing_both_orders_of_the_same_trial_never_adds_a_voltage_to_current():
    z = source("psa")
    current, voltage = read(z)
    o = opts(z)
    prepare([voltage], o)
    assert float(o["shift"]) == reference(o["ref"])
    report = prepare([current], o)
    assert "shift" not in o
    assert report.stages["rows"][0]["level"] == pytest.approx(0.2, abs=1e-6)
    prepare([voltage], o)
    assert float(o["shift"]) == reference(o["ref"])
