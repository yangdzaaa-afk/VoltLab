"""Stage statistics for a single channel with an independent clock."""

import numpy as np

from voltlab.data import be, phases
from voltlab.data.reference import reference

from .stages import PAGE_SIZE, StageReport


def verify_background(rows):
    """Reconstruct the retained pre-electrolysis background before a VLT is reopened."""
    if len(rows) != 2 or not be.before(rows[0][0]) or not len(rows[1][1][1]):
        return
    from voltlab.acquisition.checks.be_history import PRE, Storage

    monitor = Storage(PRE)
    for current in rows[0][1][2]:
        monitor.feed(float(current))
    value, count = monitor.residual()
    source = rows[1][0].source
    if source["残余电流 / A"][0] != value or source["背景取点数"][0] != count:
        raise ValueError("正式电解的背景值与预电解记录不一致")


def _potential(kind, options):
    if options.get("basis") == "original":
        return "V vs. Ref.", 0.0
    if kind == "V":
        offset = options.get("shift")
        return ("V vs. RHE", float(offset)) if offset not in ("", None) else ("V vs. Ref.", 0.0)
    if options.get("ref"):
        try:
            return "V vs. RHE", reference(options["ref"])
        except (TypeError, ValueError, KeyError):
            pass
    return "V vs. Ref.", 0.0


def statistics(items, options, *, preview=False):
    if len(items) != 1 or options.get("recipe") or options.get("mode", "raw") != "raw":
        return
    name, (kind, x, y, _) = items[0]
    if not phases.phased(name) or len(x) < 2:
        return
    v = kind == "V"
    method = name.technique
    cp = method == "CP"
    src = name.source
    meta = name.metadata
    vunit, delta = _potential(kind, options)
    if cp:
        segment = src["程序段号"]
        starts = np.r_[0, np.flatnonzero(np.diff(segment)) + 1]
        program = meta["实际计数"]
        steps = meta["恒流段数"]
        first = meta["首段状态"]
        groups = steps if v else sum((steps + int(first == i)) // 2 for i in (0, 1) if program[2 + i])
        tags = src["状态字节"][starts].astype(int)
        planned = np.asarray(program, dtype=np.int64)[tags if v else 5 - tags]
        levels = src["设定电流 / mA" if v else "设定电位 / V"]
    else:
        segment = None
        starts = np.array([0])
        groups = 1
        planned = np.array([meta["计划点数"]])
    stops = np.r_[starts[1:], len(x)]
    received = len(starts)
    if received > groups or np.any(stops - starts > planned):
        raise ValueError("读数超过计划阶段或点数")
    dt = meta["记录间隔 / s"] if method == "BE" else meta["电位采样间隔 / s"]

    def row(i):
        a, b = int(starts[i]), int(stops[i])
        span = slice(a, b)
        total = b - a
        step = int(segment[a]) if cp else 1
        if cp:
            setpoint = float(levels[a])
        elif method == "BE":
            setpoint = meta["设定电位 / V"]
            step = 2 if meta["预电解点数"] and not be.before(name) else 1
        else:
            setpoint = meta["溶出电流幅值 / mA"] if v else meta["沉积电位 / V"]
        if not v:
            setpoint += delta
        # A voltage trace contains a commanded current, not a measured
        # current. Only integrate the actual current channel within a stage.
        charge = None
        if not v and total >= 2:
            charge = float(np.trapezoid(y[span], x[span]) * 1e6)
        values = y[span] + delta if v else y[span] * 1e6
        return dict(
            cycle=1,
            step=step,
            first=a + 1,
            last=b,
            t0=float(x[a]),
            t1=float(x[b - 1]),
            n=total,
            planned=int(planned[i]),
            complete=bool(total == planned[i]),
            level=float(setpoint),
            dt=float(dt if cp or v or method == "BE" or total < 2 else (x[b - 1] - x[a]) / (total - 1)),
            mean=float(np.mean(values)),
            end=float(values[-1]),
            charge=charge,
            totalTime=float(src["累计时间 / s"][b - 1]),
        )

    def page(lo, hi):
        return [row(i) for i in range(lo, hi)]

    paged = preview and received > PAGE_SIZE
    msg = (
        "按总历时显示，未采样时段留空。"
        if cp
        else (
            "从溶出开始计时，累计时间含沉积和静置。" if v else "按沉积读数实际时刻计算，不外推到零时刻。"
        )
    )
    if method == "BE":
        msg = f"每 {dt:.7g} s 记录 {meta['每组读数']} 个读数的均值。ΔQ 为首末点间的梯形积分。累积电量含首间隔，逐个读数计算。"
    elif not v:
        msg += "每段电量只积分首末读数之间的区间，单点留空。"
    report = StageReport(
        method=method,
        phased=True,
        voltage=v,
        phase=meta["通道"],
        description=msg,
        cycles=1,
        groups=groups,
        received=received,
        complete=int(np.count_nonzero(stops - starts == planned)),
        paged=paged,
        unit="mA" if v else vunit,
        responseUnit=vunit if v else "µA",
        rows=page(received - 6 if paged else 0, received),
        offset=delta if vunit == "V vs. RHE" else None,
    )
    if paged:
        report.page = page
    if method == "BE":
        report["electrolysis"] = dict(q=float(src["接收累积电量 / C"][-1] * 1e6))
        if "净电量 / C" in src:
            report["electrolysis"].update(
                residual=float(src["残余电流 / A"][-1] * 1e6),
                points=int(src["背景取点数"][-1]),
                removed=float(src["扣除电量 / C"][-1] * 1e6),
                net=float(src["净电量 / C"][-1] * 1e6),
            )
    elif not v and not cp:
        report.update(native=float(src["原厂监测电量 / C"][-1] * 1e6))
    if "单独读数" in meta:
        single = meta["单独读数"]
        report["single"] = dict(label=single["通道"], time=single["时间 / s"])
    return report
