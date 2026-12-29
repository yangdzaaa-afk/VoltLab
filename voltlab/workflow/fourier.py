"""One FTACV view shared by live acquisition, review, data tables and export."""

import numpy as np

from voltlab.analysis import fourier
from voltlab.analysis.core import number
from voltlab.data.bench import internal
from voltlab.data.fourier import REOPENED, Sampling, orders
from voltlab.data.units import scale_current
from voltlab.workflow import ft_alignment


class FourierRows(list):
    """Carry plot semantics independently of display units and custom labels."""

    def __init__(self, rows, view):
        super().__init__(rows)
        self.ft_view = view
        self.linear_frequency = view == "spectrum"


def available(item, *, check_turn=False):
    name, (kind, *_) = item
    if kind != "E" or getattr(name, "technique", None) != "FTACV":
        return None
    try:
        grid = Sampling.from_metadata(name.metadata)
    except ValueError:
        return None
    source = getattr(name, "source", None) or {}
    return dict(
        bands=len(orders(grid.points)),
        total=grid.total,
        points=grid.points,
        hz=grid.frequency,
        old=REOPENED in source,
        **({"turn": True} if check_turn and ft_alignment.review(item) else {}),
    )


def update_bench(info, item, *, fitted=False, aligned=False):
    """Only the latest complete cycle. A partial one stays in raw storage."""
    label, (_, x, y, _) = item
    if not available(item) or label.metadata.get("溢出点数"):
        return
    turn = ft_alignment.review(item)
    if turn:
        info.update(turn=turn.report, aligned=aligned)
        if aligned:
            y = turn.aligned(y)
    grid = Sampling.from_metadata(label.metadata)
    cycles, tail = divmod(len(y), grid.points)
    info.update(ft=True, cycles=cycles, tail=tail, period=grid.points, frequency=grid.frequency)
    if cycles:
        end = cycles * grid.points
        last = slice(end - grid.points, end)
        group = (fourier.joint if fitted else fourier.periods)(x[last], y[last], grid.points)
        info.update(fundamental=float(group.peak[0, 0] * 1e6), dc=float(group.dc[0] * 1e6))
        if fitted:
            info.update(
                fitted=True, drift=float(group.slope[0] * 1e6), residual=float(group.residual[0] * 1e9)
            )


def views(bands):
    return ("dc", "rms", "spectrum", "all", *(f"h{k}" for k in range(1, bands + 1)))


def estimator(method, choice, points):
    if method not in ("fft", "joint"):
        raise ValueError("请核对谐波计算方式")
    if method == "joint":
        if points < 16:
            raise ValueError("联合拟合每周期至少需要 16 点")
        if choice not in ("all", *(f"h{k}" for k in orders(points))):
            raise ValueError("联合拟合仅用于可分辨的周期谐波峰值")
    return method


def _series(name, x, y, grid, choice, fit):
    source = getattr(name, "source", None) or {}
    bands = len(orders(grid.points))
    if choice == "reopened":
        if REOPENED not in source:
            raise ValueError("只有已核对坐标的 BIN 支持原厂重开电位")
        previous = np.asarray(source[REOPENED])
        if previous.shape != x.shape or not np.isfinite(previous).all():
            raise ValueError("原厂重开电位列与实际记录不符")
        yield "原厂重开电位", previous, y, "仅切换坐标，原始电流不变"
        return
    if choice in ("oldAC", "oldDC", *(f"old{k}" for k in range(1, bands + 1))):
        if len(x) != grid.total:
            raise ValueError("请在接收完整条记录后查看原厂导出对照")
        index = {"oldAC": 0, "oldDC": 1}.get(choice)
        if index is None:
            index = int(choice[3:]) + 1
        series = fourier.legacy(x, y, grid.points, grid.segments)[index]
        caption = ("绝对交流", "直流")[index] if index < 2 else f"第 {index - 1} 次谐波"
        detail = (
            "周期平均电流"
            if index == 1
            else "平均绝对偏差" + (" · 回扫按原厂取负" if grid.segments == 2 else "")
        )
        yield "原厂 · " + caption, series.x, series.y, f"{series.block} 点分组 · {detail}"
        return
    if choice not in views(bands):
        raise ValueError(f"请选择可分辨的分量。每周期 {grid.points} 点最多支持第 {bands} 次谐波")
    cycles, tail = divmod(len(y), grid.points)
    info = f"{cycles:,} 个完整周期" + (f" · 末尾 {tail} 点保留在原始记录" if tail else "")
    if choice == "spectrum":
        s = fourier.spectrum(y, grid.points, grid.frequency)
        yield "单边频谱", s.x, s.y, info + f" · 频率间隔 {grid.frequency / cycles:.5g} Hz"
        return
    result = fit if fit is not None else fourier.periods(x, y, grid.points)
    if fit is not None:
        info += f" · 线性漂移与六阶谐波联合拟合 · 最大残差有效值 {max(fit.residual) * 1e9:.5g} nA"
    if choice == "dc":
        yield "直流", result.x, result.dc, info + " · 周期均值"
    elif choice == "rms":
        yield "交流有效值", result.x, result.rms, info + " · 每周期扣除直流均值"
    else:
        for k in orders(grid.points) if choice == "all" else [int(choice[1:])]:
            yield f"{k}f", result.x, result.peak[:, k - 1], info + f" · {k * grid.frequency:.6g} Hz 峰值"


def curves(items, options):
    if options.get("recipe") or number(options, "r"):
        raise ValueError("FTACV 使用原始采样，请先停用处理步骤和 iR 校正")
    choice = options.get("ftView", "h1")
    if not isinstance(choice, str):
        raise ValueError("请核对 FTACV 显示分量")
    area = number(options, "area")
    if area < 0:
        raise ValueError("电极面积必须为正")
    shift = number(options, "shift")
    frequency = choice == "spectrum"
    bias = not frequency and all(internal(name) for name, _ in items)
    labels = (
        "Frequency (Hz)"
        if frequency
        else "DC bias (mV)"
        if bias
        else "Potential (V vs. RHE)"
        if options.get("shift")
        else "Potential (V, raw ref)",
        "Current density (mA cm⁻²)" if area else "Current (A)",
    )
    rows, notes = [], []
    for item in items:
        name, (_, x, y, _) = item
        if not available(item):
            raise ValueError("请选择带周期设置的 FTACV 原始电流")
        grid = Sampling.from_metadata(name.metadata)
        if len(x) != len(y) or not 0 < len(y) <= grid.total:
            raise ValueError("FTACV 采样点数与设置不符")
        if choice != "reopened" and len(y) < grid.points * (1 if frequency else 2):
            if frequency:
                raise ValueError(f"频谱等待一个完整周期 · 需要 {grid.points} 点")
            raise ValueError(f"谐波曲线等待两个完整周期 · 需要 {grid.points * 2} 点")
        method = estimator(options.get("ftMethod", "fft"), choice, grid.points)
        y, turn = ft_alignment.signal(item, options)
        if turn:
            notes.append(f"{name} · {turn.caption}")
        fit = fourier.joint(x, y, grid.points) if method == "joint" else None
        display = _series(name, x, y, grid, choice, fit)
        for title, a, b, detail in display:
            axis = a if frequency else a * 1000 if bias else a + shift
            values = b * 1000 / area if area else b
            caption = title if choice == "all" and len(items) == 1 else f"{name} · {title}"
            rows.append((caption, axis, values, None))
            notes.append(f"{caption} · {detail}")
    (xlabel, ylabel), rows, notes = scale_current((labels, rows, notes), options.setdefault("paper", {}))
    if choice == "rms":
        ylabel = ylabel.replace("Current", "AC RMS current")
    elif choice == "spectrum" or choice == "all" or choice.startswith("h"):
        ylabel = ylabel.replace("Current density", "Current density amplitude").replace(
            "Current (", "Current amplitude ("
        )
    elif choice.startswith("old") and choice != "oldDC":
        ylabel = ylabel.replace(
            "Current",
            "Signed current MAD"
            if any(Sampling.from_metadata(item[0].metadata).segments == 2 for item in items)
            else "Current MAD",
        )
    display_rows = FourierRows(rows, choice)
    display_rows.fitted = fit is not None
    display_rows.aligned = options.get("ftAlignment") == "aligned"
    if len(items) == 1 and (choice == "all" or choice.startswith("h")):
        name, (_, x, _, _) = items[0]
        grid = Sampling.from_metadata(name.metadata)
        stats = []
        for j, (_, a, b, _) in enumerate(rows, 1):
            k = j if choice == "all" else int(choice[1:])
            i = int(np.argmax(b))
            stats.append(
                dict(
                    order=k,
                    hz=k * grid.frequency,
                    index=i + 1,
                    value=float(b[i]),
                    potential=float(a[i]) if b[i] > 0 else None,
                )
            )
        count, tail = divmod(len(x), grid.points)
        display_rows.harmonics = dict(
            orders=stats,
            cycles=count,
            points=grid.points,
            remaining=tail,
            unit=ylabel.split("(")[-1].rstrip(")"),
            basis="内阻直流偏置" if bias else "RHE" if options.get("shift") else "原始参比",
            potentialUnit="mV" if bias else "V",
        )
        if fit is not None:
            i = int(np.argmax(fit.residual))
            display_rows.harmonics["fit"] = dict(
                residual=float(fit.residual[i] * 1e9),
                index=i + 1,
                lastDrift=float(fit.slope[-1] * 1e6),
                dof=grid.points - 14,
            )
    return (xlabel, ylabel), display_rows, notes
