from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.acquisition.test_timed_trial import read, source
from voltlab.data import TraceName, phases
from voltlab.reporting import workbook
from voltlab.workflow.coulometry import background_data
from voltlab.workflow.phase_report import verify_background
from voltlab.workflow.pipeline import prepare


def test_electrolysis_charge_and_ratio_have_different_limits_in_the_same_record():
    z = source(preTime=5, dt=0.035, ratio=1, charge="0.00001")
    pre, main = read(z)
    options = dict(mode="raw", basis="raw", ref=z.design["ref"], conditionsFrom=z.design, paper={})
    assert not prepare([pre], options.copy()).checks
    report = prepare([main], options)
    assert any("首次低于" in note for note in report.checks)
    assert any("首次达限" in note for note in report.checks)
    st = report.stages
    s = st["electrolysis"]
    assert s["points"] == 10
    assert s["net"] == pytest.approx(s["q"] - s["removed"])
    assert st["rows"][0]["level"] == pytest.approx(0.2)
    assert st["rows"][0]["step"] == 2
    assert st["rows"][0]["charge"] != pytest.approx(s["q"])
    wb = load_workbook(BytesIO(workbook.book(report, [main], options)), read_only=True)
    try:
        sheet = wb["分时响应"]
        for column, key in zip("DFHJL", ["q", "residual", "points", "removed", "net"], strict=True):
            assert sheet[column + "3"].value == pytest.approx(s[key])
    finally:
        wb.close()


@pytest.mark.parametrize("manual", ["", "-5.32", "0", "3"])
def test_net_charge_workbook_has_every_point_and_does_not_touch_measured_charge(manual):
    z = source(preTime=2, dt=0.035, duration=10)
    item = read(z)[1]
    n, (_, x, y, _) = item
    options = dict(mode="netCharge", beResidual=manual, paper={"chargeUnit": "mC"})
    originals = [v.copy() for v in n.source.values()]
    result = prepare([item], options)
    q = n.source["接收累积电量 / C"]
    bg = float(manual) * 1e-6 if manual else n.source["残余电流 / A"][0]
    assert result[0][1] == "Charge (mC)"
    assert np.array_equal(result[1][0][2], q * 1000)
    assert np.array_equal(result[1][1][2], (q - bg * x) * 1000)
    assert all(np.array_equal(a, b) for a, b in zip(originals, n.source.values(), strict=True))
    wb = load_workbook(BytesIO(workbook.book(result, [item], options)), read_only=True)
    try:
        sheet = wb["电量核对"]
        assert sheet["D1"].value == pytest.approx(bg)
        assert ("手动" in sheet["B1"].value) == bool(manual)
        rows = np.array(list(sheet.values)[2:])
        np.testing.assert_allclose(
            rows, np.column_stack([x, q, bg * x, q - bg * x]), rtol=1e-13, atol=1e-24
        )
        assert len(list(wb["原始1"].values)) == len(y) + 2
    finally:
        wb.close()


@pytest.mark.parametrize("kind", ["t", "C"])
def test_imported_be_allows_signed_manual_correction_only_on_real_charge(kind):
    name = TraceName("bulk")
    name.technique = "BE"
    charge = np.array([1.0, 2.0, 3.0]) * 1e-4
    x = np.array([0.5, 1.0, 1.5])
    name.source = {"原表电量 / C": charge} if kind == "t" else {}
    data = (name, (kind, x, charge if kind == "C" else np.ones(3), None))
    with pytest.raises(ValueError, match="未记录预电解"):
        prepare([data], dict(mode="netCharge"))
    for bad in ("nan", "-inf", "abc", False):
        with pytest.raises(ValueError):
            prepare([data], dict(mode="netCharge", beResidual=bad))
    result = background_data([data], dict(beResidual=-100))
    assert np.allclose(result[-1], charge + 0.0001 * x)
    if kind == "t":
        name.source = {}
        with pytest.raises(ValueError, match="原始累积电量"):
            background_data([data], dict(beResidual=-100))


def test_inconsistent_pre_electrolysis_and_main_record_is_detected():
    items = read(source(preTime=2))
    n, (_, x, _, _) = items[1]
    s = n.source
    s["残余电流 / A"] = s["残余电流 / A"] + 1e-5
    s["扣除电量 / C"] = s["残余电流 / A"] * x
    s["净电量 / C"] = s["接收累积电量 / C"] - s["扣除电量 / C"]
    phases.validate(items)
    with pytest.raises(ValueError, match="背景"):
        verify_background(items)


@pytest.mark.parametrize(
    "field", ["量程码 1", "累积原码 1", "首组电流和 / A", "净电量 / C", "接收累积电量 / C", "接收序号"]
)
def test_grouped_word_and_background_inconsistencies_are_rejected(field):
    items = read(source(preTime=2, dt=0.035))
    values = items[1][0].source
    values[field] = values[field].copy()
    values[field][0] += 100
    with pytest.raises(ValueError):
        phases.validate(items)


def test_worksheet_split_does_not_skip_or_repeat_any_points(monkeypatch):
    z = source(dt=0.1, preTime=1, duration=1, ratio=0)
    item = read(z)[1]
    monkeypatch.setattr(workbook, "POINTS_PER_SHEET", 4)
    opts = dict(mode="netCharge", paper={})
    report = prepare([item], opts)
    wb = load_workbook(BytesIO(workbook.book(report, [item], opts)), read_only=True)
    try:
        for group in ("结果1", "结果2", "原始1", "电量核对"):
            blocks = [list(wb[group + suffix].values) for suffix in ("", "-2", "-3")]
            assert [len(b) for b in blocks] == [6, 6, 4]
            assert blocks[0][:2] == blocks[1][:2] == blocks[2][:2]
            assert [row[0] for b in blocks for row in b[2:]] == pytest.approx(item[1][1])
    finally:
        wb.close()
