"""Write impedance results to an analysis workbook."""

from voltlab.data.tables import literal


def spreadsheet(wb, rows):
    p = wb.create_sheet("电路参数")
    p.freeze_panes = "B2"
    for col in "ABCDEFGHIJKLMN":
        p.column_dimensions[col].width = 18
    p.column_dimensions["A"].width = 32
    p.append(
        [
            "数据",
            "元件名",
            "类型",
            "节点 A",
            "节点 B",
            "参数",
            "单位",
            "数值",
            "锁定",
            "下限",
            "上限",
            "标准误",
            "状态",
        ]
    )
    for d in rows.details:
        for v in d["parameters"]:
            p.append(
                [
                    literal(d["file"]),
                    literal(v["name"]),
                    v["kind"],
                    v["a"],
                    v["b"],
                    v["label"],
                    v["unit"],
                    v["value"],
                    v["fixed"],
                    v["lower"],
                    v["upper"],
                    v["se"],
                    "已拟合" if rows.fitted else "模型对照",
                ]
            )
    for i, (name, f, z, pred, used) in enumerate(rows.spectra, 1):
        ws = wb.create_sheet("阻抗残差" + str(i))
        ws.freeze_panes = "D3"
        for col in "ABCDEFGHIJKLMN":
            ws.column_dimensions[col].width = 21
        info = rows.details[i - 1]
        ws.append(
            [
                literal(str(name)),
                "RMSE / Ω",
                info["rmse"],
                "加权 RMS",
                info["weighted"],
                "有效秩",
                info["rank"],
                "自由参数数",
                info["free"],
                "条件数",
                info["condition"],
                " · ".join(info["warning"]),
            ]
        )
        ws.append(
            [
                "原始点号",
                "f / Hz",
                "纳入统计",
                "测量 Re / Ω",
                "测量 Im / Ω",
                "模型 Re / Ω",
                "模型 Im / Ω",
                "模型−数据 Re / Ω",
                "模型−数据 Im / Ω",
                "ΔRe / |Z| (%)",
                "ΔIm / |Z| (%)",
            ]
        )
        for n, (f0, zz, pp, flag) in enumerate(zip(f, z, pred, used), 1):
            d = pp - zz
            ws.append(
                [
                    n,
                    f0,
                    bool(flag),
                    zz.real,
                    zz.imag,
                    pp.real,
                    pp.imag,
                    d.real,
                    d.imag,
                    100 * d.real / abs(zz) if zz else None,
                    100 * d.imag / abs(zz) if zz else None,
                ]
            )
