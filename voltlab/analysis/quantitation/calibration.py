"""Calibration, standard addition, and general XY analysis. SI units are never inferred."""

import math
import re

import numpy as np


def scalar(value, label="数值", lo=None):
    try:
        x = float(value)
        if np.isfinite(x) and not isinstance(value, bool) and abs(x) <= 1e50 and (lo is None or x >= lo):
            return x
    except (ValueError, OverflowError, TypeError):
        pass
    raise ValueError(
        label + (" 必须为不小于 " + str(lo) + " 的有限数值" if lo is not None else " 需要有限数值")
    )


def clean(s, n=60):
    return re.sub(r"[\x00-\x1f]", " ", str(s))[:n].strip()


def single(value):
    with np.errstate(over="ignore", invalid="ignore"):
        v = np.asarray(value, dtype="<f4").astype(float)
    if not np.isfinite(v).all():
        raise ValueError("原厂单精度范围不足，请更换单位或选用普通回归")
    return float(v) if not v.ndim else v


def line(x, y, weights=None, legacy=False):
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.ndim != 1 or x.shape != y.shape or len(x) < 2:
        raise ValueError("至少需要两行成对数据")
    if legacy:
        x, y = single(x), single(y)
    w = np.ones_like(x) if weights is None else np.asarray(weights, float)
    if w.shape != x.shape or not (np.isfinite(w + x + y).all() and min(w) > 0):
        raise ValueError("数据和权重应为有效数字，权重必须为正")
    sx = float(w.sum())
    mx = float(x @ w / sx)
    my = float(y @ w / sx)
    xx = float(((x - mx) ** 2) @ w)
    yy = float(((y - my) ** 2) @ w)
    xy = float(((x - mx) * (y - my)) @ w)
    if xx <= 0 or np.ptp(x) == 0:
        raise ValueError("标准值完全相同，无法确定斜率")
    m = single(xy / xx) if legacy else xy / xx
    b = single(my - m * mx) if legacy else my - m * mx
    r = max(-1.0, min(1.0, xy / math.sqrt(xx) / math.sqrt(yy))) if yy > 0 else None
    if legacy and r is not None:
        r = single(r)
    return m, b, r


def fit_curve(x, y, mode="external", rule="linear", weights=None):
    if mode not in ("external", "addition", "volume", "xy"):
        raise ValueError("未知标定方式")
    if rule not in ("linear", "chi21", "weighted", "origin"):
        raise ValueError("请选择回归方式")
    addition = mode in ("addition", "volume")
    if addition and rule == "origin":
        raise ValueError("标准加入法需要非零截距")
    if rule == "chi21" and mode not in ("external", "addition"):
        raise ValueError("21.02 选项只适用于外标法和等体积加标")
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    n = len(x)
    if n < 2 or len(y) != n:
        raise ValueError("至少需要两行有效标准数据")
    if not np.all(np.isfinite(x + y)):
        raise ValueError("请检查标准值")
    if mode != "xy" and min(x) < 0:
        raise ValueError("浓度和加标量不能为负")
    if addition and (x[0] != 0 or min(x) != 0 or max(x) <= 0):
        raise ValueError("标准加入的首行填写未加标样品，横坐标为 0")
    legacy = rule == "chi21"
    limit = 5 if addition else 6
    if legacy and n > limit:
        raise ValueError(f"21.02 界面最多 {limit} 行有效数据，请选普通回归")
    if legacy and not addition and n < 3:
        raise ValueError("原厂外标法至少需要 3 个标准点")
    if legacy and addition and y[0] == 0:
        raise ValueError("原厂标准加入法要求未加标信号不为零")
    w = np.ones(n)
    if rule == "weighted":
        w = np.asarray(weights, dtype=float)
        if w.shape != x.shape or not np.isfinite(w).all() or min(w) <= 0:
            raise ValueError("请为每个标准点填写正权重")
        w = w / w.max()
    if legacy:
        x, y = single(x), single(y)
        if addition and n >= 3:
            w[0] += 1000.0
    m, b, r = line(x, y, w, legacy)
    if rule == "origin":
        m = float((x * y) @ w / ((x * x) @ w))
        b = 0.0
    if mode != "xy" and abs(m) < 1e-280:
        raise ValueError("斜率为零，无法反推浓度")
    if legacy and m <= 0:
        raise ValueError("原厂浓度计算要求正斜率，可选择峰高绝对值或普通回归")
    if legacy and addition and n == 2:
        b = float(y[0])
        r = 1.0
    concentration = None
    if addition:
        concentration = single(y[0] / m) if legacy else float(b / m)
    pred = m * x + b
    res = y - pred
    sse = float(w @ (res**2))
    sst = float(w @ ((y - np.average(y, weights=w)) ** 2))
    r2 = (1.0 - sse / sst) if sst > 0 and np.ptp(y) > 0 else None
    dof = n - (1 if rule == "origin" else 2)
    slope_se = intercept_se = None
    if dof > 0 and not (legacy and addition):
        var = sse / dof
        avg = float(np.average(x, weights=w))
        sxx = float(np.sum(w * (x if rule == "origin" else x - avg) ** 2))
        slope_se = math.sqrt(var / sxx)
        if rule != "origin":
            intercept_se = math.sqrt(var * (1 / w.sum() + avg * avg / sxx))
    return dict(
        m=m,
        b=b,
        r=r,
        r2=r2,
        slopeSE=slope_se,
        interceptSE=intercept_se,
        n=n,
        rmse=float(np.sqrt(np.mean(res**2))),
        value=concentration,
        baseline=float(y[0]) if addition else None,
        fitted=pred.tolist(),
        error=res.tolist(),
        weights=w.tolist(),
    )


def inverse(y, m, b, legacy=False):
    if not m:
        raise ValueError("斜率为零，无法计算浓度")
    return single((single(y) - b) / m) if legacy else float((y - b) / m)


def pick_index(x, y, lo, hi, policy="first", ordinal=1):
    lo, hi = sorted((lo, hi))
    candidates = [j for j, (e, h) in enumerate(zip(x, y)) if lo <= e <= hi and h != 0]
    if not candidates:
        return None, 0
    if policy == "first":
        return candidates[0], len(candidates)
    if policy == "largest":
        return max(candidates, key=lambda i: abs(y[i])), len(candidates)
    if policy == "index":
        if ordinal < 1:
            raise ValueError("峰序号从 1 开始")
        return (candidates[ordinal - 1] if ordinal <= len(candidates) else None), len(candidates)
    raise ValueError("请选择窗口内的取峰规则")


class QuantRows(list):
    def __init__(self):
        super().__init__()
        self.stats = {}
        self.entries = []
        self.edge = None
        self.line = None
        self.guides = []
        self.title = ""
        self.tags = []


def normalize_rows(o):
    mode = o.get("method", "external")
    rule = o.get("rule", "linear")
    rows = o.get("rows", [])
    if not isinstance(rows, list) or len(rows) > 20000:
        raise ValueError("每页最多 20000 行")
    v0 = stock = None
    if mode == "volume":
        v0 = scalar(o.get("initial"), "初始体积", 1e-15)
        stock = scalar(o.get("stock"), "标准液浓度", 1e-15)
    data = []
    for i, row in enumerate(rows, 1):
        title = f"第 {i} 行"
        role = row.get("role", "standard")
        if role not in ("standard", "sample", "skip"):
            raise ValueError(title + " 的类型无效")
        if role == "skip" or all(str(row.get(k, "")).strip() == "" for k in ("x", "y")):
            continue
        if role == "sample" and mode != "external":
            raise ValueError(title + " 仅外标法可选择未知样品")
        y = scalar(row.get("y"), title + " 信号")
        x = scalar(row.get("x"), title + " 横坐标") if role == "standard" else None
        rawx, rawy = x, y
        if mode == "volume":
            if x < 0:
                raise ValueError("累计加标体积不可为负")
            y = y * (v0 + x) / v0
            x = stock * x / v0
        weight = (
            scalar(row.get("weight", 1), title + " 权重", 1e-16)
            if rule == "weighted" and role == "standard"
            else 1.0
        )
        data.append(
            dict(
                index=i,
                name=clean(row.get("name", ""), 128) or title,
                role=role,
                x=x,
                y=y,
                rawx=rawx,
                rawy=rawy,
                weight=weight,
                dilution=scalar(row.get("dilution", 1), title + " 稀释倍数", 1e-12)
                if role == "sample"
                else 1.0,
                origin=clean(row.get("origin", ""), 30000),
            )
        )
    return data


def label(title, unit):
    title = clean(title)
    unit = clean(unit, 24)
    return f"{title} ({unit})" if unit else title


def compute(o):
    mode = o.get("method", "external")
    rule = o.get("rule", "linear")
    data = normalize_rows(o)
    standards = [d for d in data if d["role"] == "standard"]
    samples = [d for d in data if d["role"] == "sample"]
    if len(standards) < 2:
        raise ValueError("至少需要两个有效标准点")
    x, y, w = [np.array([d[key] for d in standards]) for key in ["x", "y", "weight"]]
    rows = QuantRows()
    rows.entries = data
    rows.title = clean(o.get("title", ""), 100)
    rows.append(("Standards" if mode != "xy" else "Data", x, y, None))
    rows.tags.append("standards")
    xlabel = clean(o.get("xlabel", "")) or {
        "external": "Concentration",
        "addition": "Added concentration",
        "volume": "Added amount / initial volume",
        "xy": "X",
    }.get(mode, "X")
    ylabel = clean(o.get("ylabel", "")) or ("Y" if mode == "xy" else "Peak current")
    if mode == "volume":
        ylabel = "Corrected " + ylabel
    labels = (label(xlabel, o.get("xunit", "")), label(ylabel, o.get("yunit", "")))
    notes = []
    if mode == "xy" and rule == "none":
        rows.stats = {"n": len(x)}
        rows.tags[0] = "xy"
        return labels, rows, [f"{len(x)} 个坐标点"]
    stats = rows.stats = fit_curve(x, y, mode, rule, w)
    m, b = stats["m"], stats["b"]
    for d, yy, res, ww in zip(standards, stats["fitted"], stats["error"], stats["weights"]):
        d.update(model=yy, residual=res, weight=ww)
    notes.append(f"斜率 {m:.7g}　截距 {b:.7g}　RMSE {stats['rmse']:.5g}")
    if len(x) == 2:
        notes.append("只有两个有效点，不能据此评估线性或估计标准误")
    if samples:
        for d in samples:
            if rule == "chi21" and single(d["y"]) == 0:
                raise ValueError("原厂外标法将零信号当作未填写。需要计算该点时请选择普通回归")
            xx = inverse(d["y"], m, b, rule == "chi21")
            msg = "低于标定范围" if xx < min(x) else "高于标定范围" if xx > max(x) else ""
            d.update(x=xx, concentration=xx * d["dilution"], warning=msg)
            if msg:
                notes.append(d["name"] + " · " + msg + "，存在外推")
        rows.append(
            ("Unknowns", np.array([d["x"] for d in samples]), np.array([d["y"] for d in samples]), None)
        )
        rows.tags.append("sample")
    if stats["value"] is not None:
        v = stats["value"]
        notes.append(f"原样浓度 {v:.7g} " + clean(o.get("xunit", "")))
        if v <= 0:
            notes.append("反推浓度非正，请检查空白校正、数据顺序及线性区间")
        if rule == "chi21" and len(x) >= 3:
            notes.append("未加标点权重 1001，原样浓度按未加标信号除以斜率计算")
        if mode == "volume":
            notes.append("按累计加标体积校正，假定没有中途取样或移除溶液")
        intercept = -b / m
        rows.append(("Extrapolation", np.array([intercept, 0.0]), np.array([0.0, b]), None))
        rows.tags.append("extension")
        rows.edge = intercept
        stats["crossing"] = intercept
    xx = np.array([x.min(), x.max()])
    rows.line = (xx, m * xx + b)
    return labels, rows, notes
