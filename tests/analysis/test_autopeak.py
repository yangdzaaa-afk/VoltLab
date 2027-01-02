import io
import json
from pathlib import Path

import numpy as np
import pytest
from openpyxl import load_workbook

from voltlab.analysis.peaks.autopeak import derivative, detect
from voltlab.desktop.app import Api
from voltlab.formats.dataio import TraceName, bundle
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow import sessions
from voltlab.workflow.pipeline import prepare


def demo():
    x = np.arange(600) * 0.001
    y = -1e-5 * np.exp(-(((x - 0.29) / 0.035) ** 2))
    n = TraceName("linear.bin")
    n.technique = "LSV"
    n.scan = 100
    return n, ("E", x, y, None)


@pytest.mark.parametrize("shape", ["gaussian", "diffusion"])
@pytest.mark.parametrize("sign", [-1, 1])
def test_separated_peaks(shape, sign):
    x = np.arange(1200) * 0.001
    y = sign * (np.exp(-(((x - 0.2) / 0.035) ** 2)) + np.exp(-(((x - 0.7) / 0.05) ** 2))) * 1e-5
    p = detect(x, y, 0.25, shape, "down" if sign < 0 else "up")
    assert [v.apex for v in p] == [200, 700]
    assert all(v.left < v.half < v.apex < v.right for v in p)
    if shape == "gaussian":
        assert [v.trailing for v in p] == [229, 742]
        assert p[0].area == pytest.approx(sign * 6.20348089e-7, abs=1e-13)
    else:
        assert all(v.trailing is None for v in p)
        assert p[1].area == pytest.approx(sign * 4.2400373e-7, abs=1e-13)


def test_quadratic_derivative_at_edges():
    t = np.linspace(-1, 1, 101)
    np.testing.assert_allclose(derivative(t * t, 10), 0.04 * t, atol=1e-7)


def test_no_peak_and_invalid_grid():
    _, (_, x, y, _) = demo()
    assert not detect(x, y * 0)
    assert not detect(x, np.ones_like(y))
    with pytest.raises(ValueError):
        detect(x * x, y)
    with pytest.raises(ValueError):
        detect(x, y, -1)
    with pytest.raises(ValueError):
        detect(x, y, polarity="none")


def test_scaling_and_numeric_export():
    raw = [demo()]
    o = dict(
        mode="autopeak", basis="raw", ref=dict(kind="total", offset=0.61), area=".2", peakShape="gaussian"
    )
    result = prepare(raw, o)
    m = result[1].metrics[0][1]
    assert m["Ep / V"] == pytest.approx(0.9)
    assert m["原始 Ep / V"] == pytest.approx(0.29)
    assert m["净峰高 / mA cm⁻²"] == pytest.approx(5000 * m["ip / A"])
    assert m["电量 / C"] == pytest.approx(10 * m["面积 / (V A)"])
    assert m["半高宽 / V"] == pytest.approx(0.058)
    json.dumps(frame(result, o), allow_nan=False)
    wb = load_workbook(io.BytesIO(book(result, raw, o)))
    sheet = list(wb["自动寻峰"].values)
    assert sheet[1][sheet[0].index("ip / A")] == pytest.approx(m["ip / A"])
    assert wb["原始1"]["A293"].value == pytest.approx(0.29)


def test_snapshot_recalculates(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    a = Api()
    a._add([demo()])
    opts = dict(mode="autopeak", searchWidth=".4", peakSign="down", basis="rhe")
    p = dict(ids=[0], o=opts)
    old = a._dispatch("preview", p)[5]["metrics"]
    assert len(old) == 1
    name = a._dispatch("snapshot", p)
    a._dispatch("clear", None)
    (_, ids), o, _ = a._dispatch("restore", name)
    assert a._dispatch("preview", dict(ids=ids, o=o))[5]["metrics"] == old


def two_cycles():
    name, (_, x, y, _) = demo()
    name.technique = "CV"
    name.scan = None
    x = np.tile(np.r_[x, x[::-1]], 2)
    y = np.r_[y, -y[::-1], 2 * y, -2 * y[::-1]]
    return name, ("E", x, y, None)


def test_selected_cv_cycle_keeps_detector_indices_and_full_original(tmp_path, monkeypatch):
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    sample = two_cycles()
    raw = [sample]
    _, (_, x, y, _) = sample
    o = dict(
        mode="autopeak",
        basis="raw",
        ref=dict(kind="total", offset=0.61),
        area=".2",
        peakShape="gaussian",
        scan="50",
        paper={"unit": "mA"},
    )
    full = prepare(raw, dict(o))[1].metrics
    o["cycle"] = "2"
    result = prepare(raw, o)
    selected = [m for _, m in result[1].metrics]
    assert [m["扫描段"] for m in selected] == [3, 4]
    assert [m["峰点序号"] for m in selected] == [1491, 2110]
    assert all(m["CV 圈号"] == 2 and m["序号依据"] == "原始记录" for m in selected)
    for m, (_, all_legs) in zip(selected, full[2:], strict=True):
        for key in ("起点序号", "搜索终点序号", "Ep / V", "Eh / V", "ip / A", "面积 / (V A)"):
            assert m[key] == all_legs[key]
        j = m["峰点序号"] - 1
        assert m["Ep / V"] == pytest.approx(x[j] + 0.61)
        assert m["原始峰点电流 / A"] == y[j]
        assert m["扫速来源"] == "手动输入"
        assert m["电量 / C"] == pytest.approx(20 * m["面积 / (V A)"])
        assert m["净峰高 / mA cm⁻²"] == pytest.approx(5000 * m["ip / A"])
    np.testing.assert_array_equal(result[1][0][1], prepare(raw, dict(o, mode="raw"))[1][0][1])
    wb = load_workbook(io.BytesIO(book(result, raw, o)))
    assert wb["结果1"].max_row == 1202 and wb["原始1"].max_row == 2402
    table = list(wb["自动寻峰"].values)
    assert table[1][table[0].index("电量 / C")] == pytest.approx(selected[0]["电量 / C"])
    assert table[2][table[0].index("CV 圈号")] == 2
    assert wb["原始1"]["B2112"].value == pytest.approx(y[2109])
    a = Api()
    a._add(raw)
    p = dict(ids=[0], o=o)
    before = a._dispatch("preview", p)[5]["metrics"]
    path = a._dispatch("snapshot", p)
    a._dispatch("clear", None)
    (_, ids), saved, _ = a._dispatch("restore", path)
    assert saved["cycle"] == "2" and saved["scan"] == "50"
    assert a._dispatch("preview", dict(ids=ids, o=saved))[5]["metrics"] == before


def test_selected_cycle_invalid_limits_and_no_rate():
    raw = [two_cycles()]
    o = dict(mode="autopeak", peakShape="gaussian")
    for cycle in ("bad", "-1", "1.5", "3", 0):
        with pytest.raises(ValueError, match="圈号"):
            prepare(raw, dict(o, cycle=cycle))
    with pytest.raises(ValueError, match="圈号"):
        prepare([demo()], dict(o, cycle="1"))
    with pytest.raises(ValueError, match="单条"):
        prepare(raw * 2, dict(o, scan="20"))
    with pytest.raises(ValueError, match="积分扫速"):
        prepare(raw, dict(o, scan="-20"))
    assert all(m["电量 / C"] is None for _, m in prepare(raw, dict(o, cycle="1"))[1].metrics)


def test_lsv_charge_scan_override_and_blank_preserve_original_metadata():
    item = demo()
    o = dict(mode="autopeak", peakShape="diffusion")
    stored, entered = (prepare([item], dict(o, scan=rate))[1].metrics[0][1] for rate in ("  ", "25"))
    assert stored["扫速来源"] == "记录" and stored["扫速 / (mV/s)"] == 100
    assert entered["扫速来源"] == "手动输入" and entered["扫速 / (mV/s)"] == 25
    assert entered["电量 / C"] == pytest.approx(4 * stored["电量 / C"])
    assert entered["面积 / (V A)"] == stored["面积 / (V A)"]
    assert item[0].scan == 100


def test_original_text_example_if_available():
    path = Path.home() / "Desktop/chi660/chi660e/cv1.bin"
    if not path.exists():
        pytest.skip("Local manufacturer example is optional")
    rows = prepare(bundle(path), dict(mode="autopeak", basis="rhe"))[1]
    # Text printed by CHI File Conversion for the original cv1 example.
    assert [
        (f"{m['Ep / V']:.3f}", f"{m['ip / A'] * 1e6:.3f}", f"{m['电量 / C'] * 1e6:.3f}")
        for _, m in rows.metrics
    ] == [("0.191", "6.274", "2.035"), ("0.257", "-5.910", "-1.984")]


def test_sigmoid_midpoint_is_not_an_area():
    x = np.arange(0.6, 0, -0.002)
    y = 1e-5 * (0.22 - 0.1 * x + 1 / (1 + np.exp((x - 0.32) / 0.028)))
    n = TraceName("wave.bin")
    n.technique = "NPV"
    raw = [(n, ("E", x, y, None))]
    o = dict(mode="autopeak", basis="raw", ref=dict(kind="total", offset=0.61), area=".2")
    result = prepare(raw, o)
    m = result[1].metrics[0][1]
    assert m["Ew / V"] == pytest.approx(0.93)
    assert m["原始 Ew / V"] == pytest.approx(0.32)
    assert m["iw / A"] == pytest.approx(9.9696872e-6)
    assert m["净波高 / mA cm⁻²"] == pytest.approx(5000 * m["iw / A"])
    assert m["前基线电流 / A"] == pytest.approx(1.89370655e-6)
    assert "电量 / C" not in m and "ip / A" not in m
    json.dumps(frame(result, o), allow_nan=False)
    w = load_workbook(io.BytesIO(book(result, raw, o)))
    table = list(w["自动寻峰"].values)
    assert table[1][table[0].index("iw / A")] == pytest.approx(m["iw / A"])


@pytest.mark.parametrize("sign", [1, -1])
def test_time_peak_and_signed_area(sign):
    from voltlab.analysis.peaks.autopeak import detect_time

    x = np.arange(0, 20, 0.05)
    y = 1e-6 * sign * (0.1 + 0.015 * x + np.exp(-(((x - 6) / 0.8) ** 2)))
    raw = [("time", ("t", x, y, None))]
    direction = "up" if sign > 0 else "down"
    opts = dict(mode="autopeak", timeSign=direction)
    plot = prepare(raw, opts)
    m = plot[1].metrics[0][1]
    assert m["tp / s"] == pytest.approx(6.0)
    assert m["半高宽 / s"] == pytest.approx(1.3)
    assert m["ip / A"] == pytest.approx(sign * 9.98362566e-7)
    assert m["电量 / C"] == pytest.approx(sign * 1.41095404e-6)
    json.dumps(frame(plot, opts), allow_nan=False)
    assert not detect_time(x, y, threshold=2e-6, polarity=direction)
    assert not detect_time(x, y, maximum=0.5, polarity=direction)
    with pytest.raises(ValueError):
        detect_time(x * x, y, polarity=direction)
    with pytest.raises(ValueError):
        detect_time(x, y, minimum=11)
    with pytest.raises(ValueError):
        detect_time(x, y, threshold=-1)


def test_time_dpa_asymmetry_if_available():
    from voltlab.analysis.peaks.autopeak import detect_time

    path = Path.home() / "Desktop/chi660/chi660e/dpa1.bin"
    if not path.exists():
        pytest.skip("Local manufacturer example is optional")
    _, (_, x, y, _) = bundle(path)[1]
    (p,) = detect_time(x, y, 0.5, 10, 0, "down")
    assert (p.left, p.apex, p.right) == (1, 20, 82)
    assert p.area == pytest.approx(-7.3043834e-6)
