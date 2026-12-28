"""Kinetic fitting across one or more sweeps. Loss is evaluated only on selected samples."""

import copy
import hashlib
import json
import math

import numpy as np
from scipy.optimize import least_squares

from voltlab.analysis.simulation.chemistry import Network, number, validate
from voltlab.analysis.simulation.model import simulate


def measured(items, shift, already_rhe=False, override=None):
    if not items or len(items) > 12:
        raise ValueError("请选择 1 到 12 条有扫速的电位扫描")
    data = []
    for name, (kind, x, y, _) in items:
        if kind != "E" or getattr(name, "technique", None) not in ("CV", "LSV", "TAFEL", "", None):
            raise ValueError("需要 CV 或单向极化扫描")
        if len(x) != len(y) or len(x) < 8 or not np.isfinite(y).all():
            raise ValueError("需要至少 8 对有效采样值")
        rate = (getattr(name, "scan", None) or 0) / 1000
        if override not in ("", None):
            if len(items) > 1:
                raise ValueError("多扫速联合拟合使用文件各自的扫速，不能统一覆盖")
            rate = number(override, 1e-6, 2e4, "扫速 / V s⁻¹")
        if not rate:
            raise ValueError(str(name) + " 缺少扫速，请使用一条曲线并填写扫速")
        data.append(
            (str(name), np.array(x, float) - (shift if already_rhe else 0), np.array(y, float), rate)
        )
    return data


def selection(data, fit):
    skip = number(fit.get("skip", 1), 1, 1000, "取点间隔", True)
    low = number(fit["low"], -20, 20, "拟合下限") if fit.get("low") not in ("", None) else -math.inf
    high = number(fit["high"], -20, 20, "拟合上限") if fit.get("high") not in ("", None) else math.inf
    if low >= high:
        raise ValueError("拟合下限不能大于或等于上限")
    use = []
    for name, x, y, rate in data:
        idx = np.flatnonzero((x >= low - 1e-10) & (x <= high + 1e-10))[::skip]
        if len(idx) < 6:
            raise ValueError(name + " 的拟合范围内不足 6 个点，请检查电位或取点间隔")
        use.append(idx)
    return use


def estimate(data):
    x, y = data[0][1:3]
    a, b = int(np.argmax(y)), int(np.argmin(y))
    delta = abs(x[a] - x[b])
    if a in (0, len(x) - 1) or b in (0, len(x) - 1) or delta < 0.005:
        return None
    window = max(0.04, 1.5 * delta)
    return dict(
        low=float(max(min(x), min(x[a], x[b]) - window)),
        high=float(min(max(x), max(x[a], x[b]) + window)),
        e0=float((x[a] + x[b]) / 2),
        sign="cathodic" if x[a] < x[b] else "anodic",
    )


def signature(o, data):
    model = validate(o)
    Network(model)
    selected = selection(data, model["fit"])
    model.pop("name", None)
    model.pop("legacy", None)
    model.pop("dimensionless", None)
    model["fit"] = {"vary": sorted(model["fit"].get("vary", []))}
    h = hashlib.sha256(json.dumps(model, sort_keys=True, allow_nan=False).encode())
    for (name, x, y, rate), idx in zip(data, selected):
        for a in (x, y, [rate], idx):
            h.update(np.asarray(a, "<f8").tobytes())
    return h.hexdigest()


def variables(o):
    net = Network(o)
    deps = {v["index"] for v in net.derived}
    surface = net.surface
    spec = {}

    def add(key, label, unit, path, v, lo, hi, log=True):
        spec[key] = dict(label=label, unit=unit, value=v, lo=lo, hi=hi, log=log, path=path)

    for i, q in enumerate(o["steps"]):
        label = f"{i + 1} · "
        for k in ("k", "p", "alpha"):
            if k == "p" and i in deps:
                continue
            et = q["electro"]
            path = ("steps", i, k)
            key = f"r{i}." + k
            if k == "alpha" and et:
                add(key, label + "α", "", path, q[k], 0.001, 0.999, False)
            elif k == "p" and et:
                add(key, label + "E°′", "V", path, q[k], -10.0, 10.0, False)
            elif k == "k" and et:
                add(key, label + "k⁰", "s⁻¹" if surface else "cm/s", path, q[k], 1.0e-10, 1.0e8)
            elif k in ("k", "p"):
                order = len(q["left" if k == "k" else "right"])
                unit = "s⁻¹" if order == 1 else "cm² mol⁻¹ s⁻¹" if surface else "M⁻¹ s⁻¹"
                add(key, label + ("kf" if k == "k" else "kb"), unit, path, q[k], 1.0e-12, 1.0e20)
    for i, q in enumerate(o["species"]):
        add(
            f"s{i}.c",
            q["name"] + " 初始浓度",
            "mol/cm²" if surface else "M",
            ("species", i, "c"),
            q["c"],
            1.0e-18,
            1e3,
        )
        if not surface:
            add(f"s{i}.d", q["name"] + " · D", "cm²/s", ("species", i, "d"), q["d"], 1.0e-15, 1.0)
    add("cdl", "Cdl", "µF", ("cdl",), o["cdl"], 0.0, 1.0e9, False)
    add("ru", "Ru", "Ω", ("ru",), o["ru"], 0.0, 1.0e9, False)
    return spec


def fit(doc, data, notify=None, cancel=None):
    o = validate(doc)
    settings = o.get("fit", {})
    active = settings.get("vary", [])
    if not isinstance(active, list) or not 1 <= len(active) <= 24 or len(set(active)) != len(active):
        raise ValueError("请选择 1 到 24 个待拟合量，其余参数保持固定")
    spec = variables(o)
    idx = selection(data, settings)
    if any(k not in spec for k in active):
        raise ValueError("待拟合参数已变更或由热力学约束推算，请重新选择")
    n = sum(map(len, idx))
    if n <= len(active):
        raise ValueError("可用采样点不足，请减少未知量或增大区间")
    scale = max(float(np.max(abs(row[2][use]))) for row, use in zip(data, idx))
    if not scale:
        raise ValueError("选中区间电流全为零")
    steps = number(settings.get("limit", 80), 2, 1000, "最大迭代次数", True)
    tolerance = number(settings.get("target") or 0, 0, 1e6, "绝对误差阈值")
    lower, upper, first = [], [], []
    for key in active:
        v = spec[key]
        limits = settings.get("bounds", {}).get(key, ["", ""])
        if not isinstance(limits, list) or len(limits) != 2:
            raise ValueError("拟合参数边界格式错误")
        low, high = [
            number(z, v["lo"], v["hi"], v["label"]) if z not in ("", None) else v[k]
            for z, k in zip(limits, ["lo", "hi"])
        ]
        init = v["value"]
        if not low <= init <= high or not low < high:
            raise ValueError(v["label"] + " 初值须在边界内。对数变量需要正初值")
        convert = math.log if v["log"] else float
        first.append(convert(init))
        lower.append(convert(low))
        upper.append(convert(high))

    def values(x):
        return [math.exp(z) if spec[key]["log"] else float(z) for z, key in zip(x, active)]

    def parameters(x):
        model = copy.deepcopy(o)
        for key, value in zip(active, values(x)):
            pointer = model
            path = spec[key]["path"]
            for p in path[:-1]:
                pointer = pointer[p]
            pointer[path[-1]] = value
        return model

    count = 0
    best = math.inf

    class TargetReached(Exception):
        pass

    def residual(x):
        nonlocal count, best
        model = parameters(x)
        delta = []
        for (_, e, measured, rate), mask in zip(data, idx):
            q = simulate(model, e, rate, capture=False, cancel=cancel)
            delta.append(q["i"][mask] - measured[mask])
        errors = np.concatenate(delta)
        criterion = float(np.linalg.norm(errors) / n)
        count += 1
        best = min(best, criterion)
        if notify:
            notify(dict(count=count, best=best, error=criterion, points=n))
        if criterion <= tolerance and tolerance:
            raise TargetReached(x, errors)
        return errors / scale

    try:
        r = least_squares(
            residual,
            first,
            bounds=(lower, upper),
            x_scale="jac",
            max_nfev=steps,
            diff_step=1e-5,
            xtol=1e-8,
            ftol=1e-9,
            gtol=1e-9,
        )
        x = r.x
        err = r.fun * scale
        se = [None] * len(active)
        warnings = []
        rank = int(np.linalg.matrix_rank(r.jac))
        norms = np.linalg.norm(r.jac, axis=0)
        scaled = r.jac / np.where(norms > 0, norms, 1)
        cond = float(np.linalg.cond(scaled))
        if not r.success:
            warnings.append("达到迭代上限，未收敛")
        if rank < len(active) or not math.isfinite(cond) or cond > 1e6:
            warnings.append("参数相关性过高，无法可靠区分")
        elif n > rank:
            _, s, v = np.linalg.svd(r.jac, full_matrices=False)
            var = np.sum((v / s[:, None]) ** 2, axis=0) * float(r.fun @ r.fun) / (n - rank)
            se = [
                float(math.sqrt(max(0.0, value)) * (z if spec[key]["log"] else 1.0))
                for value, key, z in zip(var, active, values(x))
            ]
        for k, m in zip(active, r.active_mask):
            if m:
                warnings.append(spec[k]["label"] + " 到达边界")
        success = bool(r.success)
    except TargetReached as end:
        x, err = end.args
        rank = None
        cond = None
        se = [None] * len(active)
        warnings = ["达到指定误差，提前结束。未评估标准误"]
        success = True
    cfg = validate(parameters(x))
    network = Network(cfg)
    metrics = [
        dict(
            key=k,
            label=spec[k]["label"],
            unit=spec[k]["unit"],
            initial=spec[k]["value"],
            estimate=val,
            se=s,
        )
        for k, val, s in zip(active, values(x), se)
    ]
    return dict(
        settings=cfg,
        match=signature(cfg, data),
        converged=success,
        rank=rank,
        condition=cond if cond is not None and math.isfinite(cond) else None,
        n=n,
        calls=count,
        rmse=float(np.linalg.norm(err) / math.sqrt(n)),
        error=float(np.linalg.norm(err) / n),
        warnings=warnings,
        parameters=metrics,
        derived=network.derived,
    )
