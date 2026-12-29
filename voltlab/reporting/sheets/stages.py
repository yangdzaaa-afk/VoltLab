"""Stepwise potential, current and charge in acquisition order."""


def spreadsheet(wb, report):
    sheet = wb.create_sheet("分段响应")
    sheet.freeze_panes = "E5"
    for k in "ABCDEFGHIJKLMNOPQRSTU":
        sheet.column_dimensions[k].width = 18
    sheet.append(
        [
            "方法",
            report["method"],
            "已收齐段数",
            report["complete"],
            "计划总段数",
            report["groups"],
            "末段比例 / %",
            report["tailPercent"],
            "RHE 偏移 / V",
            report["shift"],
        ]
    )
    sheet.append(
        [
            "电流来源",
            "电量变化除以时长" if report["estimated"] else "采样电流原值",
            "电量来源",
            report["chargeBasis"],
            "电位为设定值，未按电极面积归一化。段末采样属于本段。",
        ]
    )
    sheet.append(
        [
            "统计范围",
            "均值和电量使用本段实收点。仅完整阶跃计算末段均值。标准差为样本标准差。含溢出的段不作定量。",
        ]
    )
    sheet.append(
        [
            "轮次",
            "段号",
            "类型",
            "状态",
            "首点序号",
            "末点序号",
            "首点时间 / s",
            "末点时间 / s",
            "点间隔 / s",
            "实收点数",
            "计划点数",
            f"设定 / {report['unit']}",
            f"扫描终点 / {report['unit']}",
            "原设定 / V",
            "均值 / µA",
            "段电量 / µC",
            "末段点数",
            "末段均值 / µA",
            "末段标准差 / µA",
            "溢出点数",
            "原扫描终点 / V",
        ]
    )
    for r in report["rows"]:
        state = "已收齐" if r["complete"] else "未收齐"
        sheet.append(
            [
                r["cycle"],
                r["step"],
                "扫描" if r["sweep"] else "阶跃",
                state + (" · 溢出" if r["invalid"] else ""),
                r["first"],
                r["last"],
                r["t0"],
                r["t1"],
                r["dt"],
                r["n"],
                r["planned"],
                r["level"],
                r["to"],
                r["rawV"],
                r["mean"],
                r["charge"],
                r["tailCount"],
                r["tail"],
                r["sigma"],
                r["overflows"],
                r["rawToV"],
            ]
        )
