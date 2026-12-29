"""Keep FTACV period statistics together, including orders not currently plotted."""

from voltlab.analysis.core import number
from voltlab.analysis.fourier import periods
from voltlab.data.bench import internal
from voltlab.data.fourier import Sampling, orders
from voltlab.data.tables import literal


def spreadsheet(wb, items, options):
    shift = number(options, "shift")
    xlabel = "平均电位 / V vs. RHE" if options.get("shift") else "平均电位 / V（原始）"
    for i, (name, (_, x, y, _)) in enumerate(items, 1):
        grid = Sampling.from_metadata(name.metadata)
        result = periods(x, y, grid.points)
        title = "FTACV 周期分量" + (str(i) if len(items) > 1 else "")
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
