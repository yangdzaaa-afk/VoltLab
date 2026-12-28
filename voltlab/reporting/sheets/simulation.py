"""Write simulation results to an analysis workbook."""

import numpy as np

from voltlab.data.tables import literal


def spreadsheet(wb, rows):
    out = rows.cv
    o = out["settings"]
    sheet = wb.create_sheet("CV 模型")
    sheet.freeze_panes = "B2"
    for col in "ABCDEFGHI":
        sheet.column_dimensions[col].width = 22
    sheet.append(["机理", literal(o["name"]), "体系", o["system"], "电流符号", o["sign"]])
    sheet.append(["RHE 偏移 / V", rows.cv_shift, "温度 / °C", o["temp"], "面积 / cm²", o["area"]])
    sheet.append(["Ru / Ω", o["ru"], "总 Cdl / µF", o["cdl"], "计算精度", o["grid"]])
    sheet.append(["反应式", "正向 k 或 k⁰", "E°′ / V 或反向 k", "阴极 α", "约束"])
    for i, r in enumerate(o["steps"]):
        sheet.append(
            [
                r["eq"],
                r["k"],
                r["p"],
                r["alpha"] if r["electro"] else None,
                "由平衡关系推算" if any(d["index"] == i for d in out["records"][0]["derived"]) else "",
            ]
        )
    unit = "M" if o["system"] == "diffusion" else "mol/cm²"
    sheet.append(["物种", "输入 / " + unit, "起始 / " + unit, "扩散系数 / cm² s⁻¹"])
    for s, c in zip(o["species"], out["records"][0]["initial"]):
        sheet.append([s["name"], s["c"], c, s["d"] if o["system"] == "diffusion" else None])
    stats = out.get("stats")
    if stats:
        sheet.append(["收敛", stats["converged"], "条件数", stats["condition"], "秩", stats["rank"]])
        sheet.append(
            ["目标点数", stats["n"], "RMSE / A", stats["rmse"], "二范数 ÷ N / A", stats["error"]]
        )
        for s in stats["warnings"]:
            sheet.append([s])
        sheet.append(["变量", "单位", "起始值", "拟合值", "标准误"])
        for d in stats["parameters"]:
            sheet.append([d[k] for k in ("label", "unit", "initial", "estimate", "se")])
    else:
        sheet.append(["模型对照 · 未在当前数据上拟合"])
    for i, q in enumerate(out["records"]):
        measured = out["source"][i] if out["source"] else None
        ws = wb.create_sheet("CV 数值" + str(i + 1))
        ws.freeze_panes = "D3"
        t = q["t"]
        ws.append(
            [
                "数据",
                literal(measured[0]) if measured else "独立模拟",
                "扫速 / V s⁻¹",
                measured[3] if measured else o["rate"],
            ]
        )
        ws.append(
            [
                "时间 / s",
                "施加电位 / V",
                "界面电位 / V",
                "E / V RHE",
                "法拉第 / A",
                "充电 / A",
                "模型 / A",
                "输入 / A",
                "模型减输入 / A",
                "拟合区间及取点",
            ]
            + [s["name"] + " 表面 / " + unit for s in o["species"]]
        )
        column = np.zeros(len(t), bool)
        if measured:
            column[out["mask"][i]] = True
        for j, time in enumerate(t):
            obs = measured[2][j] if measured else None
            ws.append(
                [
                    time,
                    q["e"][j],
                    q["u"][j],
                    q["e"][j] + rows.cv_shift,
                    q["far"][j],
                    q["cap"][j],
                    q["i"][j],
                    obs,
                    q["i"][j] - obs if measured else None,
                    bool(column[j]),
                    *q["surface"][j],
                ]
            )
        if o["system"] == "diffusion":
            ws = wb.create_sheet("CV 剖面" + str(i + 1))
            ws.freeze_panes = "D2"
            ws.append(["时间 / s", "E / V RHE", "距离 / µm"] + [s["name"] + " / M" for s in o["species"]])
            for j, profile in zip(q["keep"], q["profiles"]):
                for dist, values in zip(q["distance"], profile):
                    ws.append([t[j], q["e"][j] + rows.cv_shift, dist * 1.0e4, *values])
