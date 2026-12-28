"""Desktop entry points for calibration and linked analytical reports."""

import csv
import io
import json
from copy import deepcopy

from voltlab.analysis.processing import derive
from voltlab.analysis.quantitation.calibration import compute
from voltlab.analysis.quantitation.report import report, responses
from voltlab.data.reference import reference
from voltlab.formats import cal_file
from voltlab.reporting.paper import chart
from voltlab.reporting.sheets.quantitation import STAT, table, workbook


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
            writer.writerows(table(rows))
            return save("Quant." + fmt, text.getvalue().encode("utf-8-sig"))
    raise ValueError("未识别的定量操作")
