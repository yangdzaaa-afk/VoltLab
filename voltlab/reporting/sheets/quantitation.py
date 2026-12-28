"""Column names, summary and worksheets for quantitative analysis."""

import io
import json

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from voltlab.data.tables import literal

FIELDS = {
    "index": "行号",
    "file": "文件序号",
    "name": "样品或文件",
    "role": "类型",
    "species": "组分",
    "stamp": "实验时间",
    "seconds": "相对时间 / s",
    "scale": "电位标度",
    "low": "窗口下限 / V",
    "high": "窗口上限 / V",
    "shape": "峰形",
    "signal": "数据变换",
    "segment": "扫描段",
    "point": "原始序号",
    "count": "候选峰数",
    "original": "参比位置 / V",
    "E": "显示位置 / V",
    "height": "带符号信号 / 基本单位",
    "unit": "响应单位",
    "response": "标定响应",
    "slope": "斜率",
    "intercept": "截距",
    "rawx": "输入 X",
    "rawy": "输入 Y",
    "x": "计算 X",
    "y": "计算 Y",
    "model": "拟合值",
    "residual": "实测−拟合",
    "dilution": "稀释倍数",
    "weight": "权重",
    "concentration": "原样浓度",
    "concentrationUnit": "浓度单位",
    "warning": "提示",
    "origin": "取值记录",
}
STAT = {
    "n": "有效点数",
    "total": "应报告数",
    "missing": "缺失数",
    "m": "斜率",
    "b": "截距",
    "r": "相关系数 r",
    "r2": "决定系数 R²",
    "slopeSE": "斜率标准误",
    "interceptSE": "截距标准误",
    "value": "原样浓度",
    "baseline": "未加标信号",
    "crossing": "X 轴交点",
    "rmse": "信号 RMSE",
    "unit": "信号单位",
    "shift": "显示偏移 / V",
}
ROLES = {"sample": "未知样品", "standard": "标准点", "skip": "忽略"}


def table(rows):
    keys = [key for key in FIELDS if any(key in d for d in rows.entries)]
    yield [FIELDS[k] for k in keys]
    for d in rows.entries:
        yield [literal(d.get(key) if key != "role" else ROLES.get(d[key], d[key])) for key in keys]


def _write(ws, table):
    for i, row in enumerate(table):
        if not i:
            ws.freeze_panes = "B2"
            for n, key in enumerate(row, 1):
                ws.column_dimensions[get_column_letter(n)].width = (
                    34 if key in ("提示", "样品或文件", "取值记录") else 20
                )
        ws.append(row)


def spreadsheet(wb, result):
    labels, rows, notes = result
    _write(wb.create_sheet("定量数据"), table(rows))
    ws = wb.create_sheet("定量摘要")
    ws.column_dimensions["A"].width = 28
    ws.column_dimensions["B"].width = 90
    ws.append(["标题", literal(rows.title)])
    ws.append(["横坐标", literal(labels[0])])
    ws.append(["纵坐标", literal(labels[1])])
    for key, name in STAT.items():
        if key in rows.stats:
            ws.append([name, rows.stats[key]])
    for note in notes:
        ws.append(["说明", literal(note)])


def workbook(result, config):
    wb = Workbook(write_only=True)
    spreadsheet(wb, result)
    ws = wb.create_sheet("设置")
    ws.column_dimensions["A"].width = 30
    ws.column_dimensions["B"].width = 85
    for k, v in config.items():
        if k == "rows":
            continue
        ws.append([literal(k), literal(v if isinstance(v, str) else json.dumps(v, ensure_ascii=False))])
    if config.get("rows"):
        fields = ["name", "role", "x", "y", "weight", "dilution", "origin"]
        table = [["样品", "类型", "原始 X", "原始 Y", "权重", "稀释倍数", "取值记录"]]
        table.extend([literal(d.get(k)) for k in fields] for d in config["rows"])
        _write(wb.create_sheet("原始录入"), table)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
