import io
import json

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.analysis.measure import branches
from voltlab.desktop.app import Api
from voltlab.formats.dataio import TraceName, bundle
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def sweep(rate=100, current=1e-3, tech="CV"):
    name = TraceName("scan.bin")
    name.technique = tech
    name.scan = rate
    x = np.array([0.0, 0.1, 0.2, 0.3, 0.4, 0.3, 0.2, 0.1, 0.0])
    y = 0.002 * x + current * np.array([0, 0, 1, 0, 0, 0, -2, 0, 0])
    return name, ("E", x, y, None)


def options(**kwargs):
    return dict(dict(mode="window", fromX=0.1, toX=0.3, paper=dict(unit="mA")), **kwargs)


def metrics(item, **opts):
    return prepare([item], options(**opts))[1].metrics[0][1]


def test_vertex_is_shared_and_integral_has_no_overlap():
    x = sweep()[1][1]
    assert branches(x) == [slice(0, 5), slice(4, 9)]
    assert sum(len(x[s]) - 1 for s in branches(x)) == len(x) - 1


@pytest.mark.parametrize("seg,charge,polarity", [(1, 0.001, "up"), (2, -0.002, "down")])
def test_baseline_and_signed_charge(seg, charge, polarity):
    m = metrics(sweep(), segment=seg, polarity=polarity)
    assert m["Ep / V"] == pytest.approx(0.2)
    assert m["基线 / mA"] == pytest.approx(0.4)
    assert m["净峰电流 / A"] == pytest.approx(charge)
    assert m["有符号净电量 / C"] == pytest.approx(charge)


def test_shift_and_density_do_not_change_physical_charge():
    m = metrics(sweep(), area=".5", basis="raw", ref=dict(kind="total", offset=0.5), fromX=0.6, toX=0.8)
    assert m["Ep / V"] == pytest.approx(0.7)
    assert m["净峰高 / mA cm⁻²"] == pytest.approx(2)
    assert m["有符号净电量 / C"] == pytest.approx(0.001)


def test_pulse_does_not_imply_scan_charge():
    assert metrics(sweep(tech="SWV"))["有符号净电量 / C"] is None


@pytest.mark.parametrize(
    "opts",
    [
        dict(segment=-1),
        dict(segment=3),
        dict(fromX=-0.2),
        dict(toX=""),
        dict(fromX=0.3),
        dict(polarity="down"),
        dict(fromX="nan"),
        dict(toX=0.15),
        dict(r=500),
    ],
)
def test_invalid_ranges_and_folded_corrected_axis(opts):
    with pytest.raises(ValueError):
        metrics(sweep(), **opts)


def test_uneven_time_interval_and_normalization():
    x = np.array([0.0, 1.0, 3.0, 4.0])
    item = ("sample", ("t", x, x * 0.001, None))
    m = metrics(item, area=2, fromX=0.5, toX=3)
    assert m["时间均值 / mA cm⁻²"] == pytest.approx(0.875)
    assert m["区间电量 / C"] == pytest.approx(0.004375)
    with pytest.raises(ValueError):
        metrics(("sample", ("t", x[::-1], x, None)))


def test_pulse_text_stats_without_charge(tmp_path):
    path = tmp_path / "test.txt"
    path.write_text("Time/s, Diff(i/A), For(i/A), Rev(i/A)\n0,2,3,1\n1,3,5,2")
    for item in bundle(path):
        assert "区间电量 / C" not in metrics(item)
        assert "积分" not in prepare([item], {})[2][0]


@pytest.mark.parametrize("k", ["rate", "sqrt"])
def test_fit_and_workbook(k):
    items = [sweep(v, 0.001 * (np.sqrt(v) if k == "sqrt" else v)) for v in (10, 20, 40)]
    o = options(relationship=k)
    result = prepare(items, o)
    assert result[1].fit == pytest.approx((1.0, 0.0, 1.0))
    json.dumps(frame(result, o), allow_nan=False)
    wb = load_workbook(io.BytesIO(book(result, items, o)))
    data = list(wb["区间测量"].values)
    assert data[1][data[0].index("残差")] == pytest.approx(0, abs=1e-12)
    assert wb["原始1"]["A4"].value == 0.1


def test_unfinished_window_never_reports_truncated_integral(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    a = Api()
    a._add([sweep()])
    p = dict(ids=[0], o=options(limit=25))
    result = a._dispatch("preview", p)
    assert result[-1]["warning"] and not result[-1]["metrics"]
    with pytest.raises(ValueError):
        a._dispatch("snapshot", p)
    p["o"] = options()
    record = a._dispatch("snapshot", p)
    a._dispatch("clear", None)
    (_, ids), o, state = a._dispatch("restore", record)
    assert state == "complete" and ids == [0]
    assert prepare(a._items, o)[1].metrics[0][1]["净峰电流 / A"] == pytest.approx(0.001)


def test_mixed_peak_series_rejected():
    for items in (
        [sweep(10), sweep(20), sweep(20)],
        [sweep(10), sweep(20), sweep(30, tech="LSV")],
        [sweep(10), sweep(20), sweep(30, -0.0001)],
    ):
        with pytest.raises(ValueError):
            prepare(items, options(relationship="sqrt"))
