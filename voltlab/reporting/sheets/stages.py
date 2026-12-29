"""Stepwise potential, current and charge in acquisition order."""


def spreadsheet(wb, report):
    if report.get("phased"):
        return phases(wb, report)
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


def phases(wb, report):
    sheet = wb.create_sheet("分时响应")
    sheet.freeze_panes = "D5"
    extra = []
    if be := report.get("electrolysis"):
        extra = ["接收累积电量 / µC", be["q"]]
        if "net" in be:
            extra.extend(
                [
                    "预电解残余电流 / µA",
                    be["residual"],
                    "取点数",
                    be["points"],
                    "扣除电量 / µC",
                    be["removed"],
                    "净电量 / µC",
                    be["net"],
                ]
            )
    for k in "ABCDEFGHIJKLMN":
        sheet.column_dimensions[k].width = 21
    sheet.append(
        [
            "方法",
            report["method"],
            "读数",
            report["phase"],
            "已收齐",
            report["complete"],
            "计划段数",
            report["groups"],
            "RHE 偏移 / V",
            report["offset"],
        ]
    )
    sheet.append(["时间与积分", report["description"]])
    sheet.append(
        [
            "单位",
            "平均值为实收点算术均值，电流和电量未按面积归一化。",
            *(
                ["原厂监测电量 / µC", report["native"], "按此前一条时间和当前全部电流均值计算。"]
                if "native" in report
                else extra
            ),
        ]
    )
    sheet.append(
        [
            "程序段",
            "设定 / " + report["unit"],
            "段首点号",
            "段末点号",
            "首点 / s",
            "末点 / s",
            "累计历时 / s",
            "实收",
            "计划",
            "均值 / " + report["responseUnit"],
            "末值 / " + report["responseUnit"],
            "段内梯形积分 / µC",
            "状态",
        ]
    )
    for r in report["rows"]:
        sheet.append(
            [
                r[k]
                for k in (
                    "step",
                    "level",
                    "first",
                    "last",
                    "t0",
                    "t1",
                    "totalTime",
                    "n",
                    "planned",
                    "mean",
                    "end",
                    "charge",
                )
            ]
            + ["完整" if r["complete"] else "片段"]
        )
