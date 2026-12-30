"""Recompute from the individual saved records when producing a group report."""

import io
import json
from copy import deepcopy

import numpy as np
from matplotlib.backends.backend_pdf import PdfPages
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from voltlab.data.tables import literal
from voltlab.experiments.current_units import current_rebase
from voltlab.experiments.thresholds import check_limit
from voltlab.reporting.paper import chart
from voltlab.workflow.worklist import analyze_saved, prior

STATE = {
    "complete": "完成",
    "stopped": "中止",
    "pending": "未运行",
    "error": "异常",
    "missing": "缺少记录",
    "incomplete": "记录未完整",
    "recording": "写入中",
}
METHOD = {
    "raw": "曲线与极值",
    "autopeak": "自动寻峰",
    "corrosion": "腐蚀分析",
    "chargeTime": "累积电量",
    "ssfSweep": "扫描分段",
    "ssfHold": "阶跃分段",
    "currentRatio": "电流比",
    "netCharge": "扣背景电量",
    "pulseCharge": "积分窗核对",
    "pulsePairs": "两组差值",
    "fourier": "谐波与频谱",
    "bode": "Bode 幅值",
    "phase": "Bode 相位",
    "negative": "Bode 负相位",
    "window": "区间测量",
    "eis": "快速 RC 拟合",
    "circuit": "等效电路",
    "cap": "双电层电容",
    "tafel": "Tafel 斜率",
    "transform": "数据变换",
    "cvmodel": "CV 机理拟合",
    "rp": "极化电阻",
    "wave": "半对数图",
}


def usable(group, step, prepare):
    if step["state"] != "complete":
        return None
    items, options, state = prior(group, step)
    if state != "complete":
        raise ValueError("记录状态已经改变，请刷新序列")
    if group.get("trial"):
        items = [items[options["capture"]["channel"]]]
        return items, *analyze_saved(group, step, items, options, prepare)
    return items, options, prepare(items, deepcopy(options))


def pdf(group, prepare):
    buf = io.BytesIO()
    with PdfPages(buf, metadata={"Title": group["title"], "Creator": "VoltLab Studio"}) as doc:
        for i, step in enumerate(group["steps"], 1):
            info = usable(group, step, prepare)
            if not info:
                continue
            items, o, result = info
            sample = step["sample"].replace("\n", " ").strip()
            caption = (
                f"{i:02}   " + (sample if len(sample) <= 38 else sample[:37] + "…") + "   " + step["type"]
            )
            if group.get("trial"):
                label = items[0][0].metadata.get("通道") or str(o["capture"]["channel"] + 1)
                caption = "模拟试读  " + caption + " · " + label
            chart(result, "pdf", o.get("paper", {}), pages=doc, caption=caption)
    return buf.getvalue()


def append(sheet, values):
    row = []
    for x in values:
        if isinstance(x, np.generic):
            x = x.item()
        if isinstance(x, (dict, list, tuple)):
            x = json.dumps(x, ensure_ascii=False, separators=(",", ":"))
        row.append(literal(x))
    sheet.append(row)


def sheet(wb, name, columns, widths=None):
    ws = wb.create_sheet(name)
    ws.freeze_panes = "C2"
    ws.sheet_view.showGridLines = False
    ws.sheet_properties.pageSetUpPr.fitToPage = True
    ws.print_title_rows = "1:1"
    ws.page_setup.orientation = "landscape"
    ws.page_setup.fitToWidth = 1
    ws.page_setup.fitToHeight = 0
    append(ws, columns)
    for i, cell in enumerate(ws[1], 1):
        ws.column_dimensions[get_column_letter(i)].width = (
            widths[i - 1] if widths and i <= len(widths) else 23
        )
        cell.font = Font(name="Microsoft YaHei", size=10, bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="194C4A")
        cell.alignment = Alignment(vertical="center")
    ws.row_dimensions[1].height = 27
    return ws


def workbook(group, prepare):
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = group["title"]
    ws = sheet(
        wb,
        "实验序列",
        [
            "序号",
            "样品",
            "方法",
            "状态",
            "方案",
            "来源",
            "分析",
            "记录点数",
            "X 轴",
            "Y 轴",
            "最小 Y",
            "最大 Y",
            "达限条件",
            "首次达限点",
            "原始坐标",
            "达限读数",
            "单位",
            "达限依据",
            "差异与提示",
            "记录文件",
            "组名",
            "记录时间",
            "原始数据 SHA-256",
        ],
        [9, 25, 13, 14, 23, 35, 20, 12, 29, 30, 17, 17, 22, 15, 18, 18, 10, 22, 54, 40, 26, 24, 70],
    )
    env = sheet(
        wb,
        "实验与分析条件",
        [
            "序号",
            "样品",
            "参比设置",
            "pH",
            "温度 / °C",
            "面积 / cm²",
            "导入标度",
            "换算至 RHE / V",
            "原始正电流",
            "方案输入标度",
            "实验参数",
            "处理步骤",
            "最终分析设置",
        ],
        [9, 25, 31, 10, 14, 14, 16, 20, 17, 16, 62, 64, 70],
    )
    desc = sheet(wb, "结果与复核", ["序号", "样品", "项目", "说明"], [9, 25, 16, 104])
    if group.get("trial"):
        channels = sheet(
            wb,
            "试读通道",
            ["序号", "样品", "性质", "方法", "通道号", "通道", "点数", "用于分析", "记录文件"],
            [8, 24, 17, 13, 9, 32, 13, 12, 38],
        )
    metrics = []
    for i, step in enumerate(group["steps"], 1):
        base = [i, step["sample"]]
        state = step["state"]
        plan = step.get("plan") or {}
        meta = [*base, step["type"], STATE.get(state, state), plan.get("name", ""), step["source"]]
        info = usable(group, step, prepare)
        warnings = "\n".join([*step.get("warnings", []), step.get("error", "")]).strip()
        files = [warnings, step.get("file", ""), group["title"], group["created"], step["digest"]]
        if not info:
            append(ws, [*meta, *([None] * 12), *files])
            continue
        items, o, result = info
        n, d = items[0]
        if group.get("trial"):
            visible = [j for j, length in enumerate(step["lengths"]) if length >= 2]
            selected = visible[o["capture"]["channel"]]
            for j, length in enumerate(step["lengths"]):
                append(
                    channels,
                    [
                        *base,
                        "模拟信号",
                        step["type"],
                        j + 1,
                        step["labels"][j],
                        length,
                        "是" if j == selected else "单点" if length == 1 else "",
                        step["file"],
                    ],
                )
        labels, rows, notes = result
        key = o["graphKind"] if o["mode"] == "special" else o["mode"]
        mode = METHOD.get(key, key)
        if key == "raw" and d[0] == "Z":
            mode = "Nyquist"
        evt = check_limit(n, d, plan) or {}
        y = rows[0][2]
        append(
            ws,
            [
                *meta,
                mode,
                len(d[1]),
                *labels,
                float(np.min(y)),
                float(np.max(y)),
                evt.get("test"),
                evt.get("point"),
                evt.get("potential", evt.get("time")),
                evt.get("value"),
                evt.get("unit"),
                evt.get("source"),
                *files,
            ],
        )
        ref = o.get("ref") or {}
        is_e = d[0] in ("E", "V", "ZE")
        origin = (
            {"raw": "参比", "rhe": "RHE", "original": "原始电位"}.get(o.get("basis")) if is_e else None
        )
        opts = {
            k: v
            for k, v in o.items()
            if k not in ("batch", "conditionsFrom", "recipe", "ref") and v != ""
        }
        fields = plan.get("fields")
        if plan.get("currentBasis") == "density":
            # Preserve the scale that gives the input values meaning, and
            # record the exact actual-current fields for standalone readers.
            fields = dict(
                currentBasis="density",
                areaCm2=plan["area"],
                inputFields=fields,
                physicalFields=current_rebase(plan, "absolute"),
            )
        append(
            env,
            [
                *base,
                ref,
                ref.get("ph") if ref.get("kind") != "total" else None,
                ref.get("temp") if ref.get("kind") != "total" else None,
                o.get("area"),
                origin,
                float(o["shift"]) if is_e and o.get("shift") not in ("", None) else None,
                o.get("currentSign"),
                plan.get("basis"),
                fields,
                o.get("recipe", []),
                opts,
            ],
        )
        for msg in notes:
            append(desc, [*base, "核对" if msg in getattr(result, "checks", []) else mode, msg])
        for _, stats in getattr(rows, "metrics", []):
            metrics.append((base, mode, stats))
        for report in getattr(rows, "corrosion", []):
            for key, value in report.items():
                if type(value) in (int, float, str):
                    append(desc, [*base, mode, key + " = " + str(value)])
    if metrics:
        keys = list(dict.fromkeys(key for _, _, stats in metrics for key in stats))
        values = sheet(wb, "峰与区间", ["序号", "样品", "分析", *keys], [9, 25, 17])
        for base, mode, stats in metrics:
            append(values, [*base, mode, *[stats.get(k) for k in keys]])
    for page in wb.worksheets:
        page.auto_filter.ref = page.dimensions
        for cells in page.iter_rows(min_row=2):
            for c in cells:
                c.font = Font(name="Microsoft YaHei", size=10, color="192B3B")
                c.alignment = Alignment(
                    vertical="center",
                    wrap_text=bool(c.value and isinstance(c.value, str) and len(c.value) > 30),
                )
                if c.row % 2 == 0:
                    c.fill = PatternFill("solid", fgColor="F0F6F5")
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def export(group, kind, prepare):
    if not any(s["state"] == "complete" for s in group["steps"]):
        raise ValueError("这组还没有已完成的实验")
    if kind == "xlsx":
        return workbook(group, prepare)
    if kind == "pdf":
        return pdf(group, prepare)
    raise ValueError("不支持此报告类型")
