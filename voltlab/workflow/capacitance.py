"""Resolve the current confirmed analysis coordinate system before recommending a target."""

import numpy as np

from voltlab.analysis.capacitance import candidate
from voltlab.analysis.core import number
from voltlab.data import bench
from voltlab.data.conditions import RECORDED, analysis_conditions, recorded_transforms
from voltlab.workflow.pipeline import potential_shift, prepare


def recommend(items, options):
    """Use exactly the selected, transformed CV coordinate basis for the suggestion."""
    if len(items) < 3 or any(
        k != "E" or getattr(n, "technique", None) != "CV" or bench.internal(n) or bench.we1(n)
        for n, (k, _, _, _) in items
    ):
        raise ValueError("请先选择至少三条已识别的样品 CV 曲线")
    if int(options.get("limit") or 100) != 100:
        raise ValueError("请先查看全程数据再推荐目标电位")
    if options.get("mode") != "cap":
        raise ValueError("请从 Cdl / ECSA 分析中推荐目标电位")
    if options.get("conditionMode") not in ("recorded", "confirmed", "saved"):
        raise ValueError("请先确认所选 CV 的共同电位标度")
    if number(options, "r"):
        raise ValueError("请先清空 iR 修正，与 Cdl 取点条件保持一致")
    # Do not mutate the user's selected analysis settings or any raw samples.
    o = dict(options, r="", paper={})
    _, mixed_original = analysis_conditions(items, o)
    if mixed_original or o.get("basis") not in ("original", "raw", "rhe", RECORDED):
        raise ValueError("所选 CV 的原始电位标度不能确认一致，请先确认共同参比")
    # First validate the exact Cdl transformation domain (including the
    # same-electrode area requirement), then render the identical processed
    # branch coordinates without needing a target to perform the regression.
    o["shift"] = "" if o["basis"] == RECORDED else potential_shift("E", o)
    recorded_transforms(items, o)
    o["mode"] = "raw"
    labels, rows, _ = prepare(items, o)
    if labels[0] not in ("Potential (V vs. RHE)", "Potential (V, raw ref)"):
        raise ValueError("当前图不存在统一的样品电位标度")
    if len(rows) != len(items):
        raise ValueError("处理步骤合并了曲线，请恢复独立扫速 CV 数据")
    result = candidate([np.asarray(row[1]) for row in rows])
    result.update(axis=labels[0], count=len(rows))
    return result
