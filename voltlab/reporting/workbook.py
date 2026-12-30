"""Create an analysis workbook from a prepared result without opening a window."""

import io
import json

from openpyxl import Workbook

from voltlab.analysis.processing import NAMES, integer
from voltlab.data.tables import columns, literal
from voltlab.reporting import time_axis
from voltlab.reporting.sheets import (
    corrosion,
    fourier,
    impedance,
    quantitation,
    simulation,
    stages,
    termination,
)


def _noise(wb, s):
    sheet = wb.create_sheet("ECN 噪声统计")
    sheet.freeze_panes = "B2"
    for col, width in zip("ABC", [34, 26, 26], strict=True):
        sheet.column_dimensions[col].width = width
    sheet.append(["原始数据", "电流 / A", "电压 / V"])
    sheet.append(["片段内实收点数", s["n"]])
    if s.get("window"):
        sheet.append(["区间起点 / s", s["window"][0]])
        sheet.append(["区间终点 / s", s["window"][1]])
    if s["issue"]:
        sheet.append(["未计算", s["issue"]])
        return
    for key, label in (
        ("mean", "均值"),
        ("span", "峰峰值"),
        ("sigma", "样本标准差"),
        ("detrended", "线性去趋势后样本标准差"),
    ):
        sheet.append([label, *[s["series"].get(k, {}).get(key) for k in ("i", "u")]])
    if s["paired"]:
        sheet.append(["噪声电阻 Rₙ / Ω", s["ratio"]])
        sheet.append(["线性去趋势后 Rₙ / Ω", s["detrendedRatio"]])
        sheet.append(["计算约定", "σU / σI，未按面积归一化"])
    sheet.append(["统计口径", "仅用实收点，不插值。样本标准差分母为 n−1。"])


def _drive(wb, drive):
    sheet = wb.create_sheet("恒流程序")
    sheet.freeze_panes = "C2"
    for col in "ABCDEFGHI":
        sheet.column_dimensions[col].width = 24
    sheet.append(
        [
            "循环",
            "阶跃",
            "有效点数",
            "末点时间 / s",
            "末点设定 / mA",
            "平均电位 / V",
            "末点电位 / V",
            "设定净电量 / mC",
        ]
    )
    for s in drive["steps"]:
        sheet.append([s[k] for k in ("cycle", "step", "n", "time", "ma", "mean", "last", "charge")])
    sheet.append(["方法", drive["method"], "电位标度", drive["basis"]])
    sheet.append(["电位下限 / V", drive["low"], "电位上限 / V", drive["high"]])
    sheet.append(["合计设定净电量 / mC", drive["charge"]])
    sheet.append(
        [
            "统计口径",
            "按各有效点对应的完整采样间隔积分，阶跃按恒流，斜坡按线性变化。电流与电量均为设定值。",
        ]
    )
    if t := drive.get("trip"):
        sheet.append(["越限点序号", "时间 / s", "越限方向", "越限电位 / V", "ADC 原码"])
        sheet.append([t["index"], t["time"], t["side"], t["value"], t["raw"]])


# Reserve two header rows on every sheet, including continuation pages.
POINTS_PER_SHEET = 1_048_574


def _pages(wb, title, first, headers, arrays):
    n = len(arrays[0])
    if not all(len(column) == n for column in arrays):
        raise ValueError("导出的各列点数不一致")
    for start in range(0, max(1, n), POINTS_PER_SHEET):
        part = start // POINTS_PER_SHEET + 1
        sheet = wb.create_sheet(title + (f"-{part}" if part > 1 else ""))
        sheet.freeze_panes = "B3"
        from openpyxl.utils import get_column_letter

        for i, key in enumerate(headers, 1):
            text = str(key)
            width = sum(1 if ord(c) < 128 else 2 for c in text)
            if i <= len(first):
                width = max(width, min(46, len(str(first[i - 1])) * 2))
            sheet.column_dimensions[get_column_letter(i)].width = min(54, max(21, width + 3))
        sheet.append(first)
        sheet.append([literal(key) for key in headers])
        stop = min(n, start + POINTS_PER_SHEET)
        for row in zip(*(column[start:stop] for column in arrays), strict=True):
            sheet.append(list(row))


def _background(wb, items, o):
    from voltlab.workflow.coulometry import background_data

    x, raw, origin, source, residual, removed, net = background_data(items, o)
    _pages(
        wb,
        "电量核对",
        ["背景来源", source, "背景电流 / A", residual, "电量来源", origin],
        ["正式电解时间 / s", "原电量 / C", "扣除电量 / C", "净电量 / C"],
        [x, raw, removed, net],
    )


def book(result, items, o):
    labels, rows, notes = result
    wb = Workbook(write_only=True)
    summary = wb.create_sheet("分析记录")
    summary.column_dimensions["A"].width = 22
    summary.column_dimensions["B"].width = 95
    from openpyxl.cell import WriteOnlyCell

    params = json.dumps(o, ensure_ascii=False)
    for i in range(0, len(params), 15000):
        chunk = WriteOnlyCell(summary, value=params[i : i + 15000])
        chunk.data_type = "s"
        summary.append(["参数" if not i else "续", chunk])
    for msg in notes:
        summary.append(["'" + str(msg) if str(msg).startswith(("=", "+", "-", "@")) else msg])
    if any(getattr(n, "metadata", None) for n, _ in items):
        meta = wb.create_sheet("采集条件")
        meta.freeze_panes = "B2"
        for col, width in zip("ABC", [32, 28, 74]):
            meta.column_dimensions[col].width = width
        meta.append(["文件", "项目", "原始设置或来源"])
        for n, _ in items:
            for title, value in (getattr(n, "metadata", None) or {}).items():
                if isinstance(value, (list, tuple, dict)):
                    value = json.dumps(value, ensure_ascii=False, allow_nan=False)
                meta.append([literal(str(n)), literal(title), literal(value)])
    termination.receipt(wb, items)
    from .sheets.impedance_trial import comparisons

    for table in comparisons(items):
        _pages(wb, *table)
    if o.get("recipe"):
        steps = wb.create_sheet("处理步骤")
        steps.column_dimensions["B"].width = 24
        steps.column_dimensions["C"].width = 85
        steps.append(["顺序", "操作", "参数 · 原始单位"])
        for i, p in enumerate(o["recipe"], 1):
            steps.append([i, NAMES[p["op"]], json.dumps(p, ensure_ascii=False)])

    if hasattr(rows, "ft_view"):
        fourier.spreadsheet(wb, items, o)
    if hasattr(rows, "cv"):
        simulation.spreadsheet(wb, rows)
    changes = [(i, p) for i, p in enumerate(o.get("recipe") or [], 1) if p["op"] == "replace"]
    if changes:
        audit = wb.create_sheet("单点修改")
        audit.freeze_panes = "B2"
        for c, width in zip("ABCDEFGHI", [10, 35, 10, 12, 18, 12, 22, 22, 42], strict=True):
            audit.column_dimensions[c].width = width
        audit.append(
            ["步骤", "输入曲线", "段号", "点序号", "原横坐标", "纵轴单位", "该步修改前", "修改后", "说明"]
        )
        for i, p in changes:
            row = [
                i,
                p.get("trace", ""),
                p.get("segment"),
                integer(p, "index", 1, 1, 10**8),
                p.get("x"),
                p.get("unit", ""),
                p.get("before"),
                float(p["value"]),
                p.get("note", ""),
            ]
            audit.append([literal(v) for v in row])
    if hasattr(rows, "corrosion"):
        corrosion.spreadsheet(wb, rows)
    if getattr(rows, "tafel", None):
        sheet = wb.create_sheet("Tafel 拟合")
        sheet.append(["文件", "斜率 / mV/dec", "截距 / mV", "R²", "拟合点数"])
        for (name, x, _, _), fit in zip(rows, rows.tafel, strict=True):
            sheet.append([literal(str(name)), *fit, len(x)])
    if hasattr(rows, "entries"):
        quantitation.spreadsheet(wb, result)
    if hasattr(rows, "spectra"):
        impedance.spreadsheet(wb, rows)
    if hasattr(rows, "special"):
        detail = wb.create_sheet("特征图逐点")
        detail.freeze_panes = "A2"
        detail.append([*labels, "拟合值", "残差"])
        for point in rows.points:
            detail.append(point)
        if rows.native_line:
            detail.append(["以下为偏移与显示缩放前的系数，单位见下一行"])
            detail.append(["斜率", "截距", "Pearson r", rows.special["nativeUnit"]])
            detail.append(list(rows.native_line))
    if o.get("mode") in ("pulseCharge", "pulsePairs"):
        from voltlab.workflow.pulse_review import review

        _, table = review(items, o)
        _pages(wb, *table)
        wb.active = wb[table[0]]
    if o.get("mode") == "netCharge":
        _background(wb, items, o)
    if hasattr(result, "stages"):
        stages.spreadsheet(wb, result.stages)
    if hasattr(result, "drive"):
        _drive(wb, result.drive)
    if hasattr(result, "noise"):
        _noise(wb, result.noise)
    if getattr(rows, "metrics", None):
        sheet = wb.create_sheet(
            "特征图"
            if hasattr(rows, "special")
            else "手动画线"
            if hasattr(rows, "hand")
            else "自动寻峰"
            if hasattr(rows, "peaks")
            else "区间测量"
        )
        sheet.freeze_panes = "B2"
        keys = list(dict.fromkeys(k for _, stats in rows.metrics for k in stats))
        from openpyxl.utils import get_column_letter

        for index in range(1, len(keys) + 2):
            sheet.column_dimensions[get_column_letter(index)].width = 28 if index == 1 else 22
        sheet.append(["文件"] + keys)
        for name, stats in rows.metrics:
            sheet.append(["'" + name] + [stats.get(k) for k in keys])
        if rows.fit:
            sheet.append(["X", labels[0], "Y", labels[1]])
            sheet.append(["斜率", "截距", "R²"])
            sheet.append(list(rows.fit))
    shown_labels, shown_rows, _ = time_axis.display_table(result, o.get("paper"))
    for group, data in [
        ("结果", shown_rows),
        ("原始", [(name, x, y, f) for name, (k, x, y, f) in items]),
    ]:
        for i, (name, x, y, f) in enumerate(data, 1):
            first = ["文件", "'" + name] + (
                ["文件扫速 / mV/s", name.scan] if getattr(name, "scan", None) else []
            )
            headers, arrays = columns(
                name, x, y, f, kind=items[i - 1][1][0] if group == "原始" else None, labels=shown_labels
            )
            _pages(wb, group + str(i), first, headers, arrays)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
