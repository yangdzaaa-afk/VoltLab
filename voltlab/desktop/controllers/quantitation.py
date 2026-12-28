"""Desktop entry points for calibration and linked analytical reports."""

import csv
import io
import json
from copy import deepcopy

from voltlab.analysis.processing import derive
from voltlab.analysis.quantitation.report import calculate, responses
from voltlab.data.reference import reference
from voltlab.desktop import dialogs
from voltlab.formats import cal_file
from voltlab.reporting.paper import chart
from voltlab.reporting.preview import frame
from voltlab.reporting.sheets.quantitation import STAT, table, workbook


def dispatch(api, cmd, p):
    q = deepcopy(p.get("q", {}))
    if cmd == "quantSave":
        ptype = p.get("format", "json")
        if ptype == "json":
            b = json.dumps(
                dict(format="VoltLab.Quant.1", config=q), allow_nan=False, ensure_ascii=False, indent=2
            ).encode()
            return dialogs.save_as("Quant.json", b)
        return dialogs.save_as("Quant." + cal_file.EXT[q["method"]], cal_file.pack(q))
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
            return dialogs.save_as("Quant.xlsx", workbook(result, q))
        if fmt in ("png", "pdf", "svg"):
            if not rows:
                raise ValueError("没有数据可绘图")
            return dialogs.save_as("Quant." + fmt, chart(result, fmt, settings))
        if fmt in ("csv", "txt"):
            text = io.StringIO(newline="")
            writer = csv.writer(text, delimiter="," if fmt == "csv" else "\t")
            writer.writerows(table(rows))
            return dialogs.save_as("Quant." + fmt, text.getvalue().encode("utf-8-sig"))
    raise ValueError("未识别的定量操作")


COMMANDS = dict.fromkeys(
    (
        "quantSave",
        "quantExtract",
        "quantPreview",
        "quantDownload",
    ),
    dispatch,
)
