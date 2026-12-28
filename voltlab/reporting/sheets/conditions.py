"""Excel comparison with the first channel pinned and raw values preserved."""

from io import BytesIO

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter


def _write(cell, value, *, heading=False, mark="same", key=False):
    missing = value is None
    if missing:
        value = "未记录"
    if isinstance(value, str) and len(value) > 32767:
        raise ValueError("原始字段超过 Excel 单元格长度限制，请从数据表核对原文")
    # Treat every imported string as text, including names starting with "=".
    cell.value = value
    if isinstance(value, str):
        cell.data_type = "s"
    elif isinstance(value, (int, float)) and 0 < abs(value) < 0.001:
        cell.number_format = "0.##############E+00"
    accent = mark != "same"
    font = "FFFFFF" if heading else "935313" if accent else "718294" if missing else "203948"
    cell.font = Font(name="Microsoft YaHei", size=10, bold=heading or key or accent, color=font)
    bg = "174B51" if heading else "FFF0D7" if accent else "EDF4F6" if key else "FFFFFF"
    cell.fill = PatternFill("solid", fgColor=bg)
    cell.alignment = Alignment(vertical="center", wrap_text=True)


def export(report):
    if len(report["names"]) > 16383:
        raise ValueError("所选通道数超过 Excel 列数限制，请分批核对")
    book = Workbook()
    book.remove(book.active)
    for title, include in (
        ("条件差异", lambda r: r["group"] != "source" and r["changed"]),
        ("采集条件", lambda r: r["group"] != "source"),
        ("文件来源", lambda r: r["group"] == "source"),
    ):
        sheet = book.create_sheet(title)
        sheet.freeze_panes = "C2"
        sheet.sheet_view.showGridLines = False
        sheet.column_dimensions["A"].width = 32
        _write(sheet.cell(1, 1), "项目", heading=True)
        sheet.row_dimensions[1].height = 42
        for j, name in enumerate(report["names"], 2):
            sheet.column_dimensions[get_column_letter(j)].width = 32
            _write(sheet.cell(1, j), ("对照 · " if j == 2 else "") + name, heading=True)
        n = 1
        for row in report["rows"]:
            if not include(row):
                continue
            n += 1
            _write(sheet.cell(n, 1), row["field"], key=True)
            for col, (value, mark) in enumerate(zip(row["values"], row["marks"], strict=True), 2):
                _write(sheet.cell(n, col), value, mark=mark)
        if n == 1:
            text = "未发现已记录条件的差异" if title == "条件差异" else "没有来源信息"
            if title == "条件差异" and len(report["names"]) == 1:
                text = "仅选了一条曲线"
            _write(sheet.cell(2, 1), text)
        else:
            sheet.auto_filter.ref = sheet.dimensions
    content = BytesIO()
    book.save(content)
    return content.getvalue()
