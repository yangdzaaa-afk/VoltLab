"""Figure interactions, raw and derived tables and exports."""

from uuid import uuid4

import numpy as np

from voltlab.analysis.processing import derive
from voltlab.data import bench
from voltlab.data.tables import choose, delimited, page, table_of
from voltlab.desktop import dialogs
from voltlab.formats.portable_csv import encode as raw_csv
from voltlab.reporting import appearance, panels, time_axis
from voltlab.reporting.paper import chart
from voltlab.reporting.preview import frame, stage_limits
from voltlab.reporting.workbook import book
from voltlab.workflow import export_preferences
from voltlab.workflow.pipeline import portion, potential_shift, prepare
from voltlab.workflow.stages import PAGE_SIZE


def rebase_anchors(api, _cmd, p):
    from voltlab.reporting.anchors import rebase

    ids = p["ids"]
    if len(set(ids)) != len(ids) or any(type(i) is not int or i < 0 or i >= len(api._items) for i in ids):
        raise ValueError("请重新选择有效的曲线")
    return rebase([api._items[i] for i in ids], p["before"], p["after"])


def panel_layout(api, _cmd, p):
    return panels.dispatch(p, api._items, prepare, dialogs.save_as)


def copy_plot(_api, _cmd, p):
    return appearance.clipboard(p)


def plot_style(_api, cmd, p):
    return appearance.profile(cmd, p)


def nearest_point(api, _cmd, p):
    if api._chart is None:
        return None
    rows, geom = api._chart
    best = None
    dx = np.log10(geom["x"]) if geom["log"] else geom["x"]
    dy = geom["y"]
    for n, (name, x, y, f) in enumerate(rows, 1):
        u = ((np.log10(x) if geom["log"] else x) - dx[0]) / (dx[1] - dx[0])
        v = (y - dy[0]) / (dy[1] - dy[0])
        dist = ((u - p["x"]) * p["w"]) ** 2 + ((v - p["y"]) * p["h"]) ** 2
        dist[(u < 0) | (u > 1) | (v < 0) | (v > 1)] = np.inf
        j = int(dist.argmin())
        if dist[j] <= 24**2 and (best is None or dist[j] < best[0]):
            best = [float(dist[j]), n, j + 1, float(x[j]), float(y[j]), float(u[j]), float(v[j])]
    return best


def data_table(api, cmd, p):
    if p.get("live"):
        if not api._session:
            raise ValueError("没有正在采集的记录")
        items, info = api._session.snapshot()
    else:
        items = [api._items[i] for i in p["ids"]]
        limit = int(p["o"].get("limit") or 100)
        if not 1 <= limit <= 100:
            raise ValueError("回放范围超出限制")
        if limit < 100:
            items = portion(items, limit)
    if not items:
        raise ValueError("尚无可用数据")
    result = prepare(items, p["o"], preview=True) if p.get("derived") else None
    if result is not None:
        settings = p["o"].get("paper") or {}
        shown = None
        # During a replay/capture, match the actual rendered time label even
        # if another committed chunk arrived while the table was being requested.
        if (
            p.get("live")
            and result[0][0] == time_axis.TIME_LABEL
            and settings.get("timeUnit", "auto") == "auto"
        ):
            current = api._chart[1].get("timeAxis") if api._chart else None
            if current:
                shown = time_axis.Axis(current["unit"])
        result = time_axis.display_table(result, settings, axis=shown)
    tables = table_of(items, result)
    index = int(p.get("index", 0))
    if cmd == "dataTable":
        return page(tables, index, int(p.get("start", 0)), int(p.get("size", 100)))
    label = ("结果" if result else "原始") + "-" + str(index + 1)
    partial = p.get("live") or int(p["o"].get("limit") or 100) < 100
    if partial:
        label += "-片段"
    table = choose(tables, index)
    data = (
        raw_csv(items[index], partial=bool(partial))
        if cmd == "csv" and result is None
        else delimited(table, "\t" if cmd == "tsv" else ",")
    )
    return dialogs.save_as("VoltLab-" + label + "." + cmd, data)


def check_recipe(api, cmd, p):
    if p["o"].get("basis") == "recorded" or p["o"].get("area") == "recorded":
        raise ValueError("按各记录换算的叠图暂不支持共同处理步骤，请分别选择曲线处理")
    if api._capture.pending:
        items, _ = api._session.snapshot()
    else:
        items = [api._items[i] for i in p["ids"]]
    o = dict(p["o"], mode="raw", r="", cycle="", scan=p["o"].get("scan", ""))
    if not items:
        raise ValueError("请先选择原始信号")
    if not bench.guard(items, o) and items[0][1][0] in ("E", "V", "ZE"):
        o["shift"] = potential_shift(items[0][1][0], o) if "basis" in o else o.get("shift", "")
    if cmd == "pointPreview":
        from voltlab.reporting.point_preview import Segment

        view = Segment(items, o, p)
        response = view.render()
        api._editor = view
        return response
    if cmd == "baselinePreview":
        from voltlab.reporting.baseline_preview import preview

        return preview(items, o, p)
    return len(derive(items, o))


def point_selection(api, cmd, p):
    view = api._editor
    if cmd == "pointClose":
        if view is not None and view.token == p["token"]:
            api._editor = None
        return
    if view is None or view.token != p["token"]:
        raise ValueError("预览已更新，请重新选点")
    return view.select(p)


def cap_target(api, _cmd, p):
    from voltlab.workflow.capacitance import recommend

    ids = p["ids"]
    if len(set(ids)) != len(ids) or any(type(i) is not int or i < 0 or i >= len(api._items) for i in ids):
        raise ValueError("请重新选择有效的 CV 曲线")
    return recommend([api._items[i] for i in ids], p["o"])


def display(api, result, options, bounds=None):
    out = frame(result, options, bounds)
    api._chart = (result[1], out[-1])
    stages = getattr(result, "stages", None)
    api._current_stages = stages if stages and stages.page else None
    return out


def stage_page(api, cmd, p):
    """Keep a fixed, read-only prefix for a dialog while acquisition carries on."""
    active = api._stage_sheet
    if cmd == "stageClose":
        if active and active[0] == p.get("token"):
            api._stage_sheet = None
        return
    page = p.get("page")
    if type(page) is not int or page < 0:
        raise ValueError("请填写有效页码")
    if "token" not in p:
        summary = api._current_stages
        if not api._chart or not summary or p.get("method") != summary["method"]:
            raise ValueError("曲线已更新，请重新打开分段响应")
        y = api._chart[0][0][2] if "zoomY" in api._chart[1]["stages"]["rows"][0] else None
        active = (uuid4().hex, summary, y)
    elif not active or active[0] != p["token"]:
        raise ValueError("分段表已关闭，请重新打开")
    token, summary, y = active
    start = page * PAGE_SIZE
    if start >= summary["received"]:
        raise ValueError("页码超过已收到的分段数")
    rows = stage_limits(summary.page(start, start + PAGE_SIZE), y)
    api._stage_sheet = active
    return dict(token=token, start=start, size=PAGE_SIZE, summary=dict(summary, rows=rows))


def render(api, cmd, p):
    items = [api._items[i] for i in p["ids"]]
    limit = int(p["o"].get("limit") or 100)
    if not 1 <= limit <= 100:
        raise ValueError("回放范围超出限制")
    if limit < 100:
        if cmd != "preview":
            raise ValueError("仅允许全程数据导出")
        items = portion(items, limit)
    result = prepare(items, p["o"], preview=cmd == "preview")
    if cmd == "preview":
        return display(api, result, p["o"])
    return dialogs.save_as(
        "VoltLab." + cmd,
        book(result, items, p["o"]) if cmd == "xlsx" else chart(result, cmd, p["o"].get("paper")),
    )


def export_settings(_api, cmd, p):
    from voltlab.reporting.origin import pair_runtime, runtime

    profile = (
        export_preferences.read() if cmd == "readExportPreferences" else export_preferences.confirm(p)
    )
    reason, backend = runtime.export_capability()
    profile["opjuBackend"] = backend
    if reason:
        profile["unavailable"] = {"opju": reason}
    else:
        profile["available"].insert(0, "opju")
        profile["unavailable"] = {}
        profile["notes"] = [
            "首次用 Origin 打开文件需允许工程事件生成原生图；若事件禁用，只能读取工作表。"
        ]
    if backend == "standalone":
        profile["notes"].append(
            "本机独立 OPJU 仅支持已验收的模板和工作表结构；导出前逐图检查，不支持时不会自动换格式。"
        )
    # Each stage/pair route has its own approved catalog; ordinary current-
    # figure capability never opens either of these gates.
    stage_reason, stage_backend = runtime.stage_export_capability()
    profile["stageOpju"] = dict(
        available=not bool(stage_reason), reason=stage_reason, backend=stage_backend
    )
    if stage_backend == "standalone":
        profile.setdefault("notes", []).append(
            "已保存的阶段 VLT/CSV 前缀仍按阶段模板验收，并保留不完整采集来源；尚不支持多栏阶段图。"
        )
    related_reason, related_backend = pair_runtime.export_capability()
    profile["relatedOpju"] = dict(
        available=not bool(related_reason),
        reason=related_reason,
        backend=related_backend,
        modes=pair_runtime.MODES,
    )
    return profile


COMMANDS = {
    "readExportPreferences": export_settings,
    "setExportPreferences": export_settings,
    "panels": panel_layout,
    "plotClipboard": copy_plot,
    "readPlotStyle": plot_style,
    "savePlotStyle": plot_style,
    "point": nearest_point,
    "rebaseAnchors": rebase_anchors,
    "stagePage": stage_page,
    "stageClose": stage_page,
    "dataTable": data_table,
    "csv": data_table,
    "tsv": data_table,
    "checkRecipe": check_recipe,
    "baselinePreview": check_recipe,
    "pointPreview": check_recipe,
    "pointSelection": point_selection,
    "pointClose": point_selection,
    "capTarget": cap_target,
    "preview": render,
    "png": render,
    "svg": render,
    "pdf": render,
    "xlsx": render,
}
