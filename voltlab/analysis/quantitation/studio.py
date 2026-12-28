"""Desktop entry points for calibration and linked analytical reports."""

from copy import deepcopy
import csv
import io
import json

from openpyxl import Workbook
from openpyxl.utils import get_column_letter

from voltlab.analysis.quantitation.calibration import compute
from voltlab.analysis.quantitation.report import responses, report
from voltlab.formats import cal_file
from voltlab.reporting.datagrid import literal
from voltlab.reporting.paper import chart
from voltlab.analysis.processing import derive
from voltlab.experiments.station import reference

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


def _table(rows):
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
    _write(wb.create_sheet("定量数据"), _table(rows))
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


def read(path):
    if path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("定量文件过大")
    raw = path.read_bytes()
    if path.suffix.lower() == ".json":
        d = json.loads(raw.decode("utf-8-sig"))
        if not isinstance(d, dict) or d.get("format") != "VoltLab.Quant.1":
            raise ValueError("请选择 VoltLab 定量文件")
        config = d.get("config", {})
        if config.get("method") not in (*cal_file.EXT, "volume"):
            raise ValueError("未识别的定量方式")
        if len(config.get("rows", [])) > 20000 or len(config.get("species", [])) > 12:
            raise ValueError("定量文件超过支持行数")
        return dict(config=config, notice="已载入 " + path.name)
    d = cal_file.unpack(raw)
    return dict(config=d, notice="已读旧格式。请核对单位和文字，旧版本保存时可能截短文本。")


def calculate(items, o, allow_empty=False):
    config = o["quant"]
    if config["method"] not in ("time", "report"):
        return compute(config)
    shift = (
        reference(o["ref"]) if config.get("scale") == "rhe" and o.get("basis", "raw") == "raw" else 0.0
    )
    if config.get("scale") == "reference" and o.get("basis") == "rhe":
        raise ValueError("原始数据已标为 RHE，请将报告窗口设为 RHE")
    result = report(items, config, shift)
    if not result[1] and not allow_empty:
        raise ValueError(result[2][1] if len(result[2]) > 1 else "没有可显示的报告项目")
    return result


def dispatch(cmd, p, api, frame, save):
    q = deepcopy(p.get("q", {}))
    if cmd == "quantSave":
        ptype = p.get("format", "json")
        if ptype == "json":
            b = json.dumps(
                dict(format="VoltLab.Quant.1", config=q), allow_nan=False, ensure_ascii=False, indent=2
            ).encode()
            return save("Quant.json", b)
        return save("Quant." + cal_file.EXT[q["method"]], cal_file.pack(q))
    items = [api._items[i] for i in p.get("ids", [])]
    o = deepcopy(p.get("o", {}))
    o["quant"] = q
    if cmd == "quantExtract" or q.get("method") in ("time", "report"):
        if int(o.get("limit", 100)) != 100:
            raise ValueError("请回到完整数据后再提取响应或计算报告")
        if not items:
            raise ValueError("请先选择数据曲线")
        if items[0][1][0] == "E" and o.get("basis", "raw") == "raw":
            o["shift"] = str(reference(o["ref"]))
        if o.get("recipe"):
            items = derive(items, o)
    if cmd == "quantExtract":
        return responses(items, o, q)
    result = calculate(items, o, True)
    labels, rows, notes = result
    settings = {k: v for k, v in o.get("paper", {}).items() if k in ("layout", "legend")}
    if cmd == "quantPreview":
        return dict(
            entries=rows.entries,
            stats={k: rows.stats[k] for k in STAT if k in rows.stats},
            notes=notes,
            labels=labels,
            img=frame(result, dict(paper=settings))[0] if rows else None,
        )
    if cmd == "quantDownload":
        fmt = p["format"]
        if fmt == "xlsx":
            if q.get("method") in ("time", "report"):
                q.update(reference=o.get("ref"), basis=o.get("basis"), recipe=o.get("recipe", []))
            return save("Quant.xlsx", workbook(result, q))
        if fmt in ("png", "pdf", "svg"):
            if not rows:
                raise ValueError("没有数据可绘图")
            return save("Quant." + fmt, chart(result, fmt, settings))
        if fmt in ("csv", "txt"):
            text = io.StringIO(newline="")
            writer = csv.writer(text, delimiter="," if fmt == "csv" else "\t")
            writer.writerows(_table(rows))
            return save("Quant." + fmt, text.getvalue().encode("utf-8-sig"))
    raise ValueError("未识别的定量操作")
