import io
import json
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.analysis.peaks.plots import KINDS
from voltlab.analysis.peaks.transforms import (
    crossing,
    current_difference,
    fit_line,
    graph_point,
    polarization,
    rp,
)
from voltlab.formats.dataio import TraceName, bundle
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import prepare


def sample(kind="peak", v=100.0, direction=1):
    x = np.arange(-300, 301) * 0.001 * direction
    name = TraceName("sample " + str(v))
    name.scan = v
    name.technique = "LSV"
    if kind == "peak":
        y = -direction * 1.0e-5 * np.sqrt(v / 100) * np.exp(-(((x - 0.02) / 0.046) ** 2))
    elif kind == "wave":
        y = -direction * 1.0e-4 * (0.1 + (1 + np.exp(-direction * x / 0.022)) ** -1 + 0.4 * x * direction)
    else:
        y = (x + 0.0346) * 1.0e-4
    return name, ("E", x, y, None)


def draw(items, kind, **o):
    return prepare(items, dict(mode="special", graphKind=kind, **o))


def test_crossing():
    assert crossing(np.array([1.0, -1.0, 1.0])) == 0
    assert crossing(np.array([2.0, -1.0, 1.0])) == 1
    assert crossing(np.array([0.0, 0.0, 1.0])) == 0
    assert crossing(np.array([-1.0, -2.0, -9.0])) is None


@pytest.mark.parametrize("direction", [1, -1])
@pytest.mark.parametrize("area", [0, 0.2, 2.0])
def test_polarization(direction, area):
    _, (_, x, y, _) = sample("rp", direction=direction)
    c, u, v = polarization(x, y, area=area)
    assert c == pytest.approx(-0.035)
    assert len(u) == 31
    assert np.all(np.sign(np.diff(u)) == direction)
    slope, _, corr = fit_line(u, v)
    assert rp(slope) == pytest.approx(10000 * (area or 1))
    assert corr == pytest.approx(1.0)


def test_zero_guard():
    x = np.linspace(-0.1, 0.1, 101)
    y = 1 + x
    with pytest.raises(ValueError, match="没有过零"):
        polarization(x, y)
    _, u, v = polarization(x, y, center=0)
    assert len(u) == 15
    with pytest.raises(ValueError, match="超出"):
        polarization(x, y, center=0.1)
    with pytest.raises(ValueError, match="不足"):
        polarization(x, y, width=0.001, center=0)
    with pytest.raises(ValueError):
        polarization(x[::-1] * 0, y)
    with pytest.raises(ValueError):
        rp(0.0)
    with pytest.raises(ValueError):
        fit_line(x, np.ones_like(x))


def test_ambiguous_targets():
    x = np.array([-2.0, -1.0, 0.0, 1.0, 2.0])
    y = x * x * x
    assert current_difference(x, y, -1.0, 1.0) == (1, 3, 2.0)
    for target in (-3.0, -0.5, -1.0, -2.0):
        with pytest.raises(ValueError):
            current_difference(x, y, target, -1.0)


@pytest.mark.parametrize("kind", list(KINDS))
def test_render_all(kind):
    items = (
        [sample("rp")]
        if kind == "rp"
        else [sample("wave")]
        if kind == "wave"
        else [sample("wave" if kind in ("levich", "kl") else "peak", v) for v in (100, 400, 900)]
    )
    o = dict(mode="special", graphKind=kind, graphRPM="100,400,900", shift=".62")
    result = prepare(items, o)
    rendered = frame(result, o)
    json.dumps(rendered, allow_nan=False)
    assert rendered[-1]["special"]["kind"] == kind
    wb = load_workbook(io.BytesIO(book(result, items, o)), read_only=True)
    assert {"特征图", "特征图逐点", "结果1", "原始1"} <= set(wb.sheetnames)
    assert [v.value for v in next(wb["特征图逐点"].rows)][:2] == list(result[0])
    wb.close()


@pytest.mark.parametrize("direction", [-1, 1])
def test_wave_guard_and_shift(direction):
    item = sample("wave", direction=direction)
    _, rows, notes = draw([item], "wave", shift="0.62")
    _, other, _ = draw([item], "wave", graphLog="chi")
    dropped = rows.metrics[0][1]["排除点数"]
    assert len(other[0][1]) == len(rows[0][1]) + dropped and dropped > 0
    _, clean, _ = draw([item], "wave")
    np.testing.assert_allclose(rows[0][2], clean[0][2] + 0.62)
    assert rows.fit[1] == pytest.approx(clean.fit[1] + 0.62)
    assert np.min(other[0][1]) == -20.0
    assert any("排除" in line for line in notes)


def test_rate_order_and_units():
    items = [sample("peak", v) for v in (400, 100, 900)]
    _, rows, _ = draw(items, "sqrt", area="1.6")
    assert rows.fit[2] > 0.999
    np.testing.assert_allclose(rows[0][1], np.sqrt([0.4, 0.1, 0.9]))
    assert np.all(rows[0][2] > 0)
    assert all(d["有符号净高 / A"] < 0 for _, d in rows.metrics)
    _, r, _ = draw(items, "rate", graphFit="off", graphRates="1，2 3")
    np.testing.assert_allclose(r[0][1], [0.001, 0.002, 0.003])
    assert r.fit is None
    _, r, _ = draw(items, "log", shift="1.1", graphLow="1.09", graphHigh="1.16")
    np.testing.assert_allclose(r[0][1], np.log10([0.4, 0.1, 0.9]), rtol=1e-6)
    assert np.allclose(r[0][2], 1.12)
    assert r.fit is None
    with pytest.raises(ValueError, match="扫速"):
        draw(items, "log", graphRates="1,2")
    with pytest.raises(ValueError, match="扫描方向"):
        draw(items + [sample(direction=-1)], "sqrt")
    with pytest.raises(ValueError, match="窗口"):
        draw(items, "sqrt", graphLow=".06", graphHigh=".1")


def test_rpm_and_pair():
    items = [sample("wave", v) for v in (100, 400, 900)]
    with pytest.raises(ValueError, match="转速"):
        draw(items, "levich")
    with pytest.raises(ValueError, match="两个电位"):
        draw(items, "kl", graphSource="pair", graphRPM="100,400,900")
    _, r, _ = draw(
        items, "kl", graphSource="pair", graphRPM="100,400,900", graphLow=".5", graphHigh=".7", shift=".6"
    )
    np.testing.assert_allclose(r[0][1], 1 / np.sqrt(2 * np.pi * np.array([100.0, 400.0, 900.0]) / 60))
    assert all("绝对电流差 / A" in d for _, d in r.metrics)
    assert graph_point("kl", 0, 1600, 1.0e-4, 0)[1] == 10000


def test_sample_lsv():
    filename = Path.home() / "Desktop/chi660/chi660e/lsv1.bin"
    if not filename.exists():
        pytest.skip("原厂 BIN 未安装")
    sample_data = bundle(filename)
    _, r, _ = draw(sample_data, "rp", shift=".6")
    assert r.special["resistance"] == pytest.approx(332149.5625)
    assert r.special["resistanceUnit"] == "Ω"
    assert r.special["count"] == 30
    _, n, _ = draw(sample_data, "rp", shift=".6", area=".2", graphCenter="1.032")
    assert n.special["resistance"] == pytest.approx(66429.9140625)
    assert n.special["resistanceUnit"] == "Ω cm²"
