"""Write corrosion results to an analysis workbook."""

from voltlab.data.tables import literal


def spreadsheet(wb, rows):
    ws = wb.create_sheet("腐蚀分析")
    ws.freeze_panes = "B2"
    ws.column_dimensions["A"].width = 33
    ws.column_dimensions["B"].width = 42
    ws.column_dimensions["C"].width = 42
    ws.append(["文件", "结果与单位", "数值"])
    for (name, *_), d in zip(rows, rows.corrosion):

        def add(key, value):
            ws.append([literal(name), key, value])

        add("计算方式", d["style"])
        add("扫描段", d["segment"])
        add("Eeq · 原始标度 / V", d["eq"])
        add("Eeq · 图上标度 / V", d["eq"] + d["shift"])
        add("电位换算 / V", d["shift"])
        for key, unit in [
            ("rp", "Rp / Ω"),
            ("icorr", "Icorr / A"),
            ("jcorr", "jcorr / A cm⁻²"),
            ("mm", "mm / y"),
            ("mil", "mil / y"),
            ("ang", "Å / min"),
            ("gram", "g / h"),
            ("cross", "双支交点 · 原始标度 / V"),
            ("intersect", "双支交点 / A"),
        ]:
            if key in d:
                add(unit, d[key])
        for key, label in [("a", "阳极"), ("c", "阴极"), ("linear", "极化电阻")]:
            q = d.get(key)
            if not q:
                continue
            add(label + " · 段内起点 / 1 起算", q["i"] + 1)
            add(label + " · 段内终点 / 1 起算", q["j"] + 1)
            add(label + " · 点数", q["n"])
            add(label + " · R²", q["r2"])
            add(label + " · 回归斜率" + (" / A V⁻¹" if key == "linear" else " / dec V⁻¹"), q["m"])
            add(label + " · 原始标度截距", q["b"])
            if key != "linear":
                add(label + " · β / mV dec⁻¹", q["beta"] * 1000)
                add(label + " · Eeq 处外推 log₁₀(|I|/A)", q["intercept"])
                add(label + " · 图上实际最小电位 / V", min(q["actual"]) + d["shift"])
                add(label + " · 图上实际最大电位 / V", max(q["actual"]) + d["shift"])
        if d["flags"]:
            add("需复核", "、".join(d["flags"]))
