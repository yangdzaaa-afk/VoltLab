"""Condition comparison must never silently fill in a reference or coerce a missing field to zero."""

from io import BytesIO

import numpy as np
import pytest
from openpyxl import load_workbook

from tests.fixtures.chi import raw_record
from voltlab.data import TraceName
from voltlab.data.conditions import comparison
from voltlab.desktop import dialogs
from voltlab.desktop.app import Api
from voltlab.formats.dataio import binary_bundle
from voltlab.reporting.sheets.conditions import export


def table(report):
    return {row["field"]: row for row in report["rows"]}


def item(label, method="CV", **metadata):
    name = TraceName(label)
    name.metadata = metadata
    name.technique = method
    return name, ("E", np.arange(5), np.arange(5), None)


def test_source_excluded_and_first_column_switches_without_mutating():
    api = Api()
    for i, rate in enumerate([0.01, 0.1, 0.5]):
        raw = raw_record(p=[0.5, 0, 0.5, -0.1, rate, 0.004, 0, 2, 0.004])
        api._add(binary_bundle(f"cv{i}.bin", raw))
    before = [dict(name.metadata) for name, _ in api._items]
    report = api._dispatch("metadata", dict(ids=[2, 0, 1]))
    rows = table(report)
    assert rows["SHA-256"]["changed"] and rows["SHA-256"]["group"] == "source"
    speed = rows["扫速 / mV s⁻¹"]
    assert speed["values"] == pytest.approx([500, 10, 100])
    assert speed["marks"] == ["same", "different", "different"]
    assert "pH" not in rows and "参比电极" not in rows
    assert [name.metadata for name, _ in api._items] == before
    assert api._dispatch("metadata", [0, 1, 2]) == before


def test_missing_fields_are_distinct_from_zero_and_text():
    items = [
        item("one", 温度=0, 备注="", 开始=True),
        item("two", 备注="0", 开始=1),
        item("three", 温度=0.0, 开始="1"),
    ]
    rows = table(comparison(items))
    assert rows["温度"]["values"] == [0, None, 0.0]
    assert rows["温度"]["marks"] == ["same", "missing", "same"]
    assert rows["开始"]["marks"] == ["same", "different", "different"]
    assert rows["备注"]["marks"] == ["same", "different", "missing"]
    assert table(comparison(items[1:] + items[:1]))["温度"]["marks"] == ["same", "missing", "missing"]


@pytest.mark.parametrize("ids", [[], [-1], [0, 0], [False], [0, 1], ["0"]])
def test_invalid_input_cannot_select_wrong_curve(ids):
    api = Api()
    api._add([item("control")])
    assert not api.call("metadata", {"ids": ids})["ok"]
    assert not api.call("conditionsExcel", {"ids": ids})["ok"]


def test_excel_preserves_cells_aliases_and_file_sources(monkeypatch):
    api = Api()
    sample = [
        item("one", 实验时间="2025-07-01", 灵敏度=1e-6, 备注="=2+5"),
        item("=1+1", 实验时间="2025-07-03", 灵敏度=1e-5, 备注="@name"),
    ]
    api._add(sample)
    monkeypatch.setattr(dialogs, "save_as", lambda title, data: data)
    data = api._dispatch("conditionsExcel", dict(ids=[0, 1]))
    wb = load_workbook(BytesIO(data))
    try:
        assert wb.sheetnames == ["条件差异", "采集条件", "文件来源"]
        diff, full, origin = wb.worksheets
        assert all(s.freeze_panes == "C2" for s in wb.worksheets)
        assert all(c.data_type != "f" for s in wb for row in s for c in row)
        assert diff["C1"].value == "=1+1"
        assert [row[0] for row in diff.values] == ["项目", "灵敏度", "备注"]
        assert tuple(diff.values)[1][1:] == pytest.approx([1e-6, 1e-5])
        assert tuple(diff.values)[2][1:] == ("=2+5", "@name")
        assert tuple(origin.values)[1] == ("实验时间", "2025-07-01", "2025-07-03")
        assert full.max_row > diff.max_row
    finally:
        wb.close()


def test_no_silent_excel_truncation_or_nonfinite_input():
    with pytest.raises(ValueError, match="无效数值"):
        comparison([item("sample", 面积=np.nan)])
    with pytest.raises(ValueError, match="长度"):
        export(comparison([item("sample", 描述="a" * 32768)]))
