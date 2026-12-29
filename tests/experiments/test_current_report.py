"""Endpoint, step and limit information must survive display and export."""

from io import BytesIO

import pytest
from openpyxl import load_workbook

from tests.experiments.test_station import setup_row
from voltlab.acquisition.examples import current_trial
from voltlab.acquisition.rx_capture import read
from voltlab.data import TraceName
from voltlab.data.current_program import statistics
from voltlab.experiments.station import resolve_drive
from voltlab.reporting.workbook import book
from voltlab.workflow.pipeline import portion, prepare


def recording(method="istep", trip=True, **updates):
    row = setup_row(method)
    row["fields"].update(updates)
    plan = resolve_drive(row)
    data, title = current_trial(plan, trip=trip)
    items = read(BytesIO(data), title, TraceName)
    o = dict(mode="raw", ref=row["ref"], basis="raw", paper={})
    return items, o, prepare(items, o)


def test_rhe_limits_trip_and_net_set_charge_have_matching_units():
    items, o, report = recording(currents="2:5,-1:2,5:.5,0:2,-.2:3")
    drive = report.drive
    assert drive["low"] == 0.0 and drive["high"] == pytest.approx(0.8)
    assert drive["n"] == 83 and drive["charge"] == pytest.approx(10.5)
    assert drive["trip"]["index"] == 84 and drive["trip"]["value"] == pytest.approx(0.82)
    assert [s["n"] for s in drive["steps"]] == [50, 20, 5, 8]
    assert drive["steps"][-1]["last"] == pytest.approx(report[1][0][2][-1])
    before = prepare(portion(items, 50), o)
    assert before.drive["trip"] is None and before.drive["segments"] == 1 and not before.checks
    assert before.drive["charge"] == pytest.approx(8.2)
    wb = load_workbook(BytesIO(book(report, items, o)), data_only=True)
    try:
        sheet = wb["恒流程序"]
        assert sheet["H2"].value == pytest.approx(10)
        assert sheet["A3"].value == 1 and sheet["B3"].value == 2
        assert sheet["D11"].value == pytest.approx(0.82)
        assert "设定电流 / mA" in [c.value for c in wb["原始1"][2]]
        assert "越限读数" in [c.value for c in wb["采集条件"]["B"]]
    finally:
        wb.close()


def test_one_row_cycles_and_window_charge_use_received_samples_only():
    items, o, report = recording(trip=False, currents="-1:.5", cycles=8)
    s = report.drive
    assert len(s["steps"]) == s["segments"] == 8 and s["charge"] == pytest.approx(-4)
    x = items[0][1][1]
    selected = statistics(items, o, (x[2], x[8]))
    assert selected["n"] == 7 and selected["charge"] == pytest.approx(-0.7)
    assert [r["n"] for r in selected["steps"]] == [3, 4]
    assert statistics(items, o, (100, 101)) is None
    assert statistics(items + items, o) is None


def test_ramp_integrates_from_initial_current_and_reports_effective_last_current():
    items, o, report = recording("cpcr", False)
    s = report.drive
    assert s["segments"] == 1 and s["steps"][0]["ma"] == 2
    assert s["charge"] == pytest.approx(15)
    assert prepare(portion(items, 50), o).drive["charge"] == pytest.approx(6.25)
    x = items[0][1][1]
    selected = statistics(items, o, (x[50], x[-1]))
    assert selected["charge"] == pytest.approx(8.75)
