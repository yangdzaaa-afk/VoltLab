"""Show complete points separately from USB fragments in a stopped recording."""

from voltlab.acquisition import trailer
from voltlab.data.tables import literal


def receipt(wb, items):
    page = None
    for name, (_, x, _, _) in items:
        meta = getattr(name, "metadata", None) or {}
        if meta.get("格式") != "VoltLab USB":
            continue
        at, extra = meta.get("请求停止时已收点数"), meta.get("停止后收齐点数")
        if type(at) is not int or type(extra) is not int or min(at, extra) < 0 or at + extra != len(x):
            continue
        if page is None:
            page = wb.create_sheet("停止核对")
            page.freeze_panes = "B3"
            for col, w in zip("ABCDEFGH", [36, 20, 19, 18, 23, 21, 20, 21], strict=True):
                page.column_dimensions[col].width = w
            page.append(["仅完整点参与分析。收尾读到的其他字节按原顺序单独存放，不作电流或电位换算。"])
            page.append(
                [
                    "记录",
                    "请求停止时点数",
                    "随后补收点数",
                    "总点数",
                    "未交付片段 / 字节",
                    "收尾余量 / 字节",
                    "结束标记 / 字节",
                    "未留原码 / 字节",
                ]
            )
        row = [literal(str(name)), at, extra, len(x)]
        stop = meta.get("停止通信")
        try:
            parts = trailer.inspect(stop)
        except ValueError:
            page.append([*row, "收尾记录不完整" if stop else "无收尾记录"])
            continue
        page.append([*row, len(parts.interrupted), parts.excess, parts.marker, parts.missing])
        for title, raw in (
            ("未交付片段", parts.interrupted),
            ("收尾余量", parts.tail[: parts.excess]),
            ("结束标记", parts.tail[parts.excess :]),
        ):
            for start in range(0, len(raw), 28):
                page.append(
                    [f"{title} · 从第 {start + 1} 字节起", raw[start : start + 28].hex(" ").upper()]
                )
