"""Keep FTACV period statistics together, including orders not currently plotted."""

from voltlab.analysis.core import number
from voltlab.analysis.fourier import joint, periods
from voltlab.data.bench import internal
from voltlab.data.fourier import Sampling, orders
from voltlab.data.tables import literal
from voltlab.workflow import ft_alignment


def spreadsheet(wb, items, options):
    shift = number(options, "shift")
    xlabel = "平均电位 / V vs. RHE" if options.get("shift") else "平均电位 / V（原始）"
    for i, (name, (_, x, y, _)) in enumerate(items, 1):
        grid = Sampling.from_metadata(name.metadata)
        y, turn = ft_alignment.signal(items[i - 1], options)
        if turn:
            alignment_sheet(
                wb, suffix=str(i) if len(items) > 1 else "", item=items[i - 1], signal=y, turn=turn
            )
        result = periods(x, y, grid.points)
        suffix = str(i) if len(items) > 1 else ""
        title = "FTACV 周期分量" + suffix
        sheet = wb.create_sheet(title)
        sheet.freeze_panes = "D4"
        for key in "ABCDEFGHIJKL":
            sheet.column_dimensions[key].width = 24
        sheet.append(
            [
                "原始记录",
                literal(str(name)),
                "基频 / Hz",
                grid.frequency,
                "未满周期的点数",
                result.remaining,
            ]
        )
        sheet.append(
            [
                "每周期点数",
                grid.points,
                "直流为带符号均值，交流为扣除直流后的有效值。各阶为单边峰值。电流统一为 A。",
                *(["已换向对齐，点号为分析序号。映射见换向核对表。"] if turn else []),
            ]
        )
        sheet.append(
            [
                "周期",
                "起始点",
                "末点",
                "平均直流偏置 / V（内阻）" if internal(name) else xlabel,
                "直流 / A",
                "交流有效值 / A",
                *[f"{k}f · {k * grid.frequency:.7g} Hz / A" for k in orders(grid.points)],
            ]
        )
        for j, (a, dc, rms, amps) in enumerate(
            zip(result.x, result.dc, result.rms, result.peak, strict=True)
        ):
            sheet.append(
                [
                    j + 1,
                    j * grid.points + 1,
                    (j + 1) * grid.points,
                    a if internal(name) else a + shift,
                    dc,
                    rms,
                    *amps,
                ]
            )

        if options.get("ftMethod") == "joint":
            fitted_sheet(wb, name, x, y, grid, suffix, xlabel, shift, aligned=bool(turn))


def fitted_sheet(wb, name, x, y, grid, suffix, xlabel, shift, *, aligned=False):
    result = joint(x, y, grid.points)
    sheet = wb.create_sheet("FTACV 联合拟合" + suffix)
    sheet.freeze_panes = "E4"
    for key in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
        sheet.column_dimensions[key].width = 23
    sheet.append(
        [
            "原始记录",
            literal(str(name)),
            "基频 / Hz",
            grid.frequency,
            "未满周期的点数",
            result.remaining,
            "残差自由度",
            grid.points - 14,
            *(["已换向对齐，点号为分析序号。映射见换向核对表。"] if aligned else []),
        ]
    )
    sheet.append(
        [
            "每周期点数",
            grid.points,
            "每周期独立拟合常量、线性漂移和 1–6 阶正余弦。每周期首点为零相位。漂移按一整个周期计，残差为均方根。列值均为原始电流单位，未除以面积。",
        ]
    )
    sheet.append(
        [
            "周期",
            "起始点",
            "末点",
            "平均直流偏置 / V（内阻）" if internal(name) else xlabel,
            "直流 / A",
            "漂移 / A 每周期",
            "残差 RMS / A",
            *[
                f"{k}f · {label} / A"
                for label in ("峰值", "正弦系数", "余弦系数")
                for k in orders(grid.points)
            ],
        ]
    )
    for j, position in enumerate(result.x):
        sheet.append(
            [
                j + 1,
                j * grid.points + 1,
                (j + 1) * grid.points,
                position if internal(name) else position + shift,
                result.dc[j],
                result.slope[j],
                result.residual[j],
                *result.peak[j],
                *result.sine[j],
                *result.cosine[j],
            ]
        )


def alignment_sheet(wb, *, suffix, item, signal, turn):
    name, (_, x, y, _) = item
    sheet = wb.create_sheet("FTACV 换向核对" + suffix)
    sheet.freeze_panes = "C5"
    for key in "ABCDEFGH":
        sheet.column_dimensions[key].width = 23
    sheet.append(["原始记录", literal(str(name)), "判别版本", turn.report["rule"]])
    sheet.append(["分析顺序", turn.caption])
    sheet.append(["末点来源", "结束标记前两字节。无单独的主机到达时间，未插值。"])
    sheet.append(
        [
            "分析序号",
            "采用原始序号",
            "直流偏置 / V",
            "同序号原电流 / A",
            "分析电流 / A",
            "采用 ADC 计数",
            "主机收到时间 / s",
        ]
    )
    words = name.source["原码字节 1–2 / LE"]
    times = name.source.get("主机收到时间 / s")
    for j, (bias, original, level) in enumerate(zip(x, y, signal, strict=True), 1):
        source = j + int(j >= turn.report["repeat_at"])
        sheet.append(
            [
                j,
                source if source <= len(y) else "结束标记前",
                bias,
                original,
                level,
                words[source - 1] if source <= len(y) else turn.report["tail"],
                times[source - 1] if times is not None and source <= len(times) else None,
            ]
        )
