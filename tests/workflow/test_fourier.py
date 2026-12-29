import io
from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.experiments.test_station import setup_row
from voltlab.acquisition.examples import modulation_trial
from voltlab.acquisition.rx_capture import read
from voltlab.data import TraceName
from voltlab.data.reference import reference
from voltlab.experiments.station import resolve_modulation
from voltlab.reporting.preview import frame
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import portion, prepare


def sample(points=32):
    row = setup_row("ftacv")
    row["fields"].update(points=points, segments=1, freq=10, sens="1e-4")
    data, title = modulation_trial(resolve_modulation(row))
    return read(io.BytesIO(data), title, TraceName), dict(
        mode="fourier", ftView="all", basis="raw", ref=row["ref"], paper={"unit": "µA"}
    )


def test_all_harmonics_live_and_scaled_with_reference_and_area():
    items, o = sample()
    labels, rows, _ = prepare(items, o)
    assert labels == ("Potential (V vs. RHE)", "Current amplitude (µA)")
    assert len(rows) == 6 and {len(r[1]) for r in rows} == {256}
    assert rows.harmonics["basis"] == "RHE"
    for i, (_, x, y, _) in enumerate(rows, 1):
        assert max(y) == pytest.approx(128 / i, abs=0.025)
        assert x[np.argmax(y)] == pytest.approx(0.2 + 0.5 * (0.18 + 0.09 * i), abs=0.0021)
        np.testing.assert_array_equal(rows[0][1], x)
    result = prepare(portion(items, 11), dict(o, area=".5"), True)
    assert result[1].harmonics["remaining"] == 8192 * 11 // 100 % 32
    np.testing.assert_allclose(result[1][1][2], rows[1][2][:28] * 2)
    assert result[0][1] == "Current density amplitude (µA cm⁻²)"
    shift = reference(o["ref"])
    changed = prepare(items, dict(o, basis="rhe", ftView="h3"))
    np.testing.assert_allclose(changed[1][0][1], rows[2][1] - shift)
    np.testing.assert_array_equal(changed[1][0][2], rows[2][2])


def test_spectrum_keeps_zero_bin_and_workbook_preserves_all_components():
    items, o = sample()
    o.update(ftView="spectrum")
    result = prepare(items, o)
    img, _, _, _, labels, geom = frame(result, o)
    assert img and geom["ftView"] == "spectrum" and labels[0] == "Frequency (Hz)"
    _, x, y, _ = result[1][0]
    assert x[0] == 0 and x[-1] == 160
    assert x[y.argmax()] == 10
    wb = load_workbook(BytesIO(book(result, items, o)), read_only=True)
    try:
        all_rows = list(wb["FTACV 周期分量"].values)
        assert all_rows[2][-1] == "6f · 60 Hz / A"
        assert len(all_rows) == 259 and all_rows[-1][1:3] == (8161, 8192)
        assert max(r[6] for r in all_rows[3:]) == pytest.approx(128e-6, abs=2.5e-8)
        assert len(list(wb["原始1"].values)) == 8194
    finally:
        wb.close()


def test_preview_does_not_export_unfinished_or_unresolvable_measurements():
    items, o = sample(256)
    with pytest.raises(ValueError, match="两个完整"):
        prepare(portion(items, 1), o, True)
    with pytest.raises(ValueError, match="接收完整"):
        prepare(portion(items, 50), dict(o, ftView="old3"), True)
    with pytest.raises(ValueError, match="原始采样"):
        prepare(items, dict(o, r=3))
    items, o = sample(4)
    for mode in ("h2", "old2", "reopened"):
        with pytest.raises(ValueError):
            prepare(items, dict(o, ftView=mode))
    assert len(prepare(items, dict(o, ftView="old1"))[1][0][1]) == 2048


def test_joint_mode_compares_unmodified_fft_and_fitted_currents_in_workbook():
    items, o = sample(128)
    name, (kind, x, _, _) = items[0]
    n = 128 * 4 + 37
    t = np.arange(n) / 128
    v = 7e-6 + 0.8e-6 * t - 2e-6 * np.sin(2 * np.pi * t) + 0.7e-6 * np.cos(6 * np.pi * t)
    v[-37:] = 0.77
    items = [(name, (kind, x[:n], v, None))]
    o.update(ftMethod="joint", area=".5")
    result = prepare(items, o, True)
    labels, rows, _ = result
    assert "density" in labels[1] and rows.fitted
    assert rows.harmonics["fit"]["lastDrift"] == pytest.approx(0.8)
    assert rows.harmonics["fit"]["residual"] < 1e-7
    assert rows.harmonics["remaining"] == 37
    np.testing.assert_allclose(rows[0][2], 4)
    np.testing.assert_allclose(rows[2][2], 1.4)
    assert frame(result, o)[-1]["ftMethod"] == "joint"
    standard = prepare(items, dict(o, ftMethod="fft"))
    assert not standard[1].fitted
    wb = load_workbook(BytesIO(book(result, items, o)), read_only=True)
    try:
        fit = list(wb["FTACV 联合拟合"].values)
        assert len(fit) == 7 and fit[0][5] == 37 and fit[0][7] == 114
        assert fit[3][3] == pytest.approx(rows[0][1][0])
        assert fit[3][5] == pytest.approx(0.8e-6)
        assert fit[3][7] == pytest.approx(2e-6)
        assert fit[3][13] == pytest.approx(-2e-6)
        assert fit[3][21] == pytest.approx(0.7e-6)
        assert wb["FTACV 周期分量"]["G4"].value == pytest.approx(standard[1][0][2][0] * 0.5e-6)
        assert len(list(wb["原始1"].values)) == n + 2
    finally:
        wb.close()


def test_fit_settings_cannot_change_frequency_or_native_comparison():
    items, o = sample(8)
    with pytest.raises(ValueError, match="16 点"):
        prepare(items, dict(o, ftMethod="joint"))
    items, o = sample(16)
    for choice in ("old1", "spectrum", "dc", "rms"):
        with pytest.raises(ValueError, match="谐波峰值"):
            prepare(items, dict(o, ftMethod="joint", ftView=choice))
    with pytest.raises(ValueError, match="计算方式"):
        prepare(items, dict(o, ftMethod="other"))
    single = prepare(items, dict(o, ftMethod="joint", ftView="h3"))
    assert single[1].harmonics["fit"]["dof"] == 2
    assert len(single[1]) == 1
