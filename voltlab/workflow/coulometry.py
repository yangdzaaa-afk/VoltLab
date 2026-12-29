"""Charge and relative current from original time series, also while receiving."""

import numpy as np

from voltlab.analysis.core import charge_text, number, small_value
from voltlab.data import be
from voltlab.experiments.thresholds import charge_series, current_ratios


class ReviewedRatios(list):
    """Crossings refer to acquired samples, never to a preview interpolation."""

    def __init__(self, threshold):
        super().__init__()
        self.ratio_threshold = float(np.float32(threshold))
        self.ratio_hits = []


def modes(method, kind="t"):
    if kind != "t":
        return ()
    if method in ("i-t", "BE"):
        return ("chargeTime", "currentRatio")
    if method in ("CA", "STEP"):
        return ("chargeTime",)
    return ()


def _cumulative(name, trace):
    _, x, y, _ = trace
    q, source = charge_series(name, trace)
    if q is None:
        # Arbitrary time axis: integrate only the region we actually have.
        # No guess for the unknown interval leading up to the first point.
        if not len(x) or not np.all(np.diff(x) > 0):
            raise ValueError("电量积分需要严格递增的采样时间")
        q = np.r_[0.0, np.cumsum(np.diff(x) * (y[:-1] + y[1:]) * 0.5)]
        source = f"从 {x[0]:.6g} s 起做梯形积分"
    elif source == "由原始电流估算":
        source = "原始电流逐点累加，含首个采样间隔"
    values = np.asarray(q, dtype=float)
    if values.shape != x.shape or not np.isfinite(values).all():
        raise ValueError("电量列与当前时间轴不匹配")
    return values, f"{source} · 末点 {charge_text(values[-1])}"


def background_data(items, options):
    """Show the measured charge and an explicitly derived background correction."""
    if len(items) != 1 or options.get("recipe"):
        raise ValueError("请选中一条未处理的正式电解记录")
    name, trace = items[0]
    k, x, _, _ = trace
    if k not in ("t", "C") or getattr(name, "technique", None) != "BE" or be.before(name):
        raise ValueError("扣背景电量仅用于 BE 正式电解通道")
    q, origin = charge_series(name, trace)
    if q is None or origin == "由原始电流估算" or not len(x) or x[0] < 0 or np.any(np.diff(x) <= 0):
        raise ValueError("扣背景需要从正式电解起算的时间和对应的原始累积电量")
    raw = np.asarray(q, dtype=float)
    if raw.shape != x.shape or not np.all(np.isfinite(raw)):
        raise ValueError("电量与时间数据不匹配")
    src = getattr(name, "source", None) or {}
    if str(options.get("beResidual", "")).strip():
        if type(options["beResidual"]) not in (str, int, float):
            raise ValueError("请核对背景电流")
        residual = number(options, "beResidual") * 1e-6
        label = "手动输入"
    elif be.trial(name) and "残余电流 / A" in src:
        residual = float(src["残余电流 / A"][0])
        label = f"预电解末段 {int(src['背景取点数'][0])} 点"
    else:
        raise ValueError("未记录预电解残余电流。请先核对记录方向，填写带正负号的背景电流（µA）")
    if not np.isfinite(residual):
        raise ValueError("背景电流必须为有限数值")
    with np.errstate(over="ignore", invalid="ignore"):
        removed = residual * x
        net = raw - removed
    if not np.isfinite(net).all():
        raise ValueError("电量超出范围，检查时间和背景电流")
    return x, raw, origin, label, residual, removed, net


def background_curve(items, options):
    x, raw, origin, label, residual, removed, net = background_data(items, options)
    name = items[0][0]
    note = (
        f"{name}  ·  背景来源 {label} · 背景电流 {small_value(residual, 'A')} · {origin} {charge_text(raw[-1])}"
        f" · 扣除电量 {charge_text(removed[-1])} · 净电量 {charge_text(net[-1])}"
    )
    rows = [("原电量", x, raw, None), ("净电量", x, net, None)]
    return ("Time (s)", "Charge (C)"), rows, [note]


def curves(items, options):
    if options.get("recipe"):
        raise ValueError("请先停用数据处理步骤，再查看按原始读数计算的电量或电流比")
    mode = options["mode"]
    charge = mode == "chargeTime"
    threshold = number(options, "reviewRatio") if not charge else 0
    if not 0 <= threshold <= 100:
        raise ValueError("请把电流比标记设在 0 到 100% 之间")
    rows, notes = (ReviewedRatios(threshold) if threshold else []), []
    for name, trace in items:
        kind, x, y, _ = trace
        if mode not in modes(getattr(name, "technique", None), kind):
            raise ValueError("请选择同类计时电流曲线。电流比支持 i-t 和 BE，电量还支持 CA 和 STEP")
        if not len(x) or len(x) != len(y):
            raise ValueError("需要时间与电流一一对应的原始读数")
        if charge:
            values, detail = _cumulative(name, trace)
            info = getattr(name, "metadata", None) or {}
            if "电量方向" in info:
                detail += " · " + info["电量方向"]
        else:
            values = current_ratios(y, name=name)
            if values is None:
                if y[0] == 0:
                    raise ValueError("初始电流为零，无法计算电流比。可查看电流或累积电量")
                raise ValueError("原始电流无法用于计算电流比")
            values = values.astype(float)
            detail = f"初始电流 {small_value(y[0], 'A')} · 末点 {values[-1]:.5g}%"
            if threshold:
                hits = np.flatnonzero(values < np.float32(threshold))
                if len(hits):
                    j = int(hits[0])
                    rows.ratio_hits.append((len(rows), j + 1, float(x[j]), float(values[j])))
                    detail += f" · 首次低于 {threshold:g}% · 对应时间 {x[j]:.7g} s · 首个读数 {values[j]:.5g}%（第 {j + 1} 点）"
                else:
                    detail += f" · 未低于 {threshold:g}%"
        rows.append((name, x, values, None))
        notes.append(f"{name}  ·  {len(x):,} 点 · {detail}")
    return ("Time (s)", "Charge (C)" if charge else "|I / I₁| (%)"), rows, notes
