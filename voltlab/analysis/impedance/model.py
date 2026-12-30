"""Passive two-terminal networks. Internal convention Z=Z'+jZ'', positive f in Hz.

Terminals 1 (current in) and 0 (return). Elements can be oriented either way.
No instrument or vendor program is needed. The chi21 option uses the angular
frequency convention observed for CD in 21.02. Other laws agree with the help.
"""

import math
import re
from copy import deepcopy

import numpy as np
from scipy.optimize import least_squares

R = ("R", "Ω", 100.0, 1e-3, 1e12)
A = ("α", "", 0.8, 1e-5, 1.0)
T = ("τ", "s", 0.01, 1e-4, 0.9999)
Y = ("Y₀", "S·s½", 0.01, 1e-12, 1e12)
B = ("δ/√D", "s½", 0.1, 1e-6, 1e3)
# Type numbers are also used in the 21.02 IMP element table.
ELEMENTS = {
    "R": ("电阻", [R]),
    "C": ("电容", [("C", "F", 1e-5, 1e-12, 1.0)]),
    "L": ("电感", [("L", "H", 1e-6, 1e-12, 1.0)]),
    "W": ("Warburg", [("Y₀", "S·s½", 0.01, 1e-6, 1.0)]),
    "Q": ("常相位元件", [("Y₀", "S·sⁿ", 1e-4, 1e-12, 1e3), ("n", "", 0.85, 1e-5, 1.0)]),
    "CC": ("Cole–Cole", [R, A, T]),
    "CD": ("Cole–Davidson", [R, A, T]),
    "OFD": ("开放有限层扩散", [Y, B]),
    "FD": ("有限层扩散", [Y, B]),
    "GI": ("Gerischer", [Y, ("k", "s⁻¹", 1.0, 1e-12, 1e12)]),
}
LAWS = {"ideal": "帮助公式", "chi21": "CHI 21.02 数值约定"}
WEIGHTS = {"modulus": "按 |Z| 加权", "unit": "等权", "components": "实虚部分别加权"}
PRESETS = {
    "rc": ("单时间常数", [("Rs", "R", 1, 2, 8), ("Rct", "R", 2, 0, 120), ("Cdl", "C", 2, 0, 2e-5)]),
    "rq": (
        "压低半圆 · CPE",
        [("Rs", "R", 1, 2, 8), ("Rct", "R", 2, 0, 120), ("Qdl", "Q", 2, 0, 8e-5, 0.86)],
    ),
    "rw": (
        "Randles · 扩散尾",
        [
            ("Rs", "R", 1, 2, 8),
            ("Rct", "R", 2, 3, 100),
            ("W1", "W", 3, 0, 0.01),
            ("Cdl", "C", 2, 0, 2e-5),
        ],
    ),
    "rqw": (
        "Randles · CPE",
        [
            ("Rs", "R", 1, 2, 8),
            ("Rct", "R", 2, 3, 100),
            ("W1", "W", 3, 0, 0.01),
            ("Qdl", "Q", 2, 0, 8e-5, 0.86),
        ],
    ),
    "two": (
        "双时间常数",
        [
            ("Rs", "R", 1, 2, 8),
            ("R1", "R", 2, 3, 30),
            ("Q1", "Q", 2, 3, 1e-5, 0.93),
            ("R2", "R", 3, 0, 120),
            ("Q2", "Q", 3, 0, 2e-3, 0.85),
        ],
    ),
    "ind": (
        "含引线电感",
        [
            ("L1", "L", 1, 2, 2e-6),
            ("Rs", "R", 2, 3, 8),
            ("Rct", "R", 3, 0, 120),
            ("Qdl", "Q", 3, 0, 8e-5, 0.86),
        ],
    ),
    "short": (
        "有限扩散 · 开放",
        [
            ("Rs", "R", 1, 2, 8),
            ("Rct", "R", 2, 3, 100),
            ("OFD1", "OFD", 3, 0, 0.01, 1.0),
            ("Cdl", "C", 2, 0, 2e-5),
        ],
    ),
    "long": (
        "有限扩散 · 阻挡",
        [
            ("Rs", "R", 1, 2, 8),
            ("Rct", "R", 2, 3, 100),
            ("FD1", "FD", 3, 0, 0.01, 1.0),
            ("Cdl", "C", 2, 0, 2e-5),
        ],
    ),
    "one": ("单元件", [("R1", "R", 1, 0, 100)]),
}


def preset(key="rc"):
    return dict(
        law="ideal",
        elements=[dict(name=n, kind=k, a=a, b=b, values=list(v)) for n, k, a, b, *v in PRESETS[key][1]],
    )


def catalog():
    return dict(
        kinds=ELEMENTS,
        laws=LAWS,
        weights=WEIGHTS,
        presets={k: [s, preset(k)] for k, (s, _) in PRESETS.items()},
    )


def element(kind, jw, v, law="ideal"):
    """Impedance and derivatives with respect to ln(parameter)."""
    p = v[0]
    if kind == "R":
        z = np.full_like(jw, p, dtype=complex)
        return z, [z]
    if kind == "C":
        z = 1 / (p * jw)
        return z, [-z]
    if kind == "L":
        z = p * jw
        return z, [z]
    if kind == "W":
        z = 1 / (p * np.sqrt(jw))
        return z, [-z]
    q = v[1]
    if kind == "Q":
        z = 1 / (p * jw**q)
        return z, [-z, -q * z * np.log(jw)]
    if kind == "CC":
        h = np.log(jw * v[2])
        t = np.exp(q * h)
        z = p / (1 + t)
        d = -z * q * t / (1 + t)
        return z, [z, d * h, d]
    if kind == "CD":
        t = jw * v[2]
        h = np.log(1 + t)
        factor = t / (1 + t)
        if law == "chi21":
            # In 21.02 tau enters the angle but is absent from the magnitude.
            h = np.log(np.abs(1 + jw)) + 1j * h.imag
            factor = 1j * factor.imag
        z = p * np.exp(-q * h)
        return z, [z, -z * q * h, -z * q * factor]
    if kind in ("FD", "OFD"):
        s = np.sqrt(jw)
        t = q * s
        h = np.ones_like(t)
        small = t.real <= 24
        h[small] = np.tanh(t[small])
        a = 1 / (p * s)
        dh = t * (1 - h * h)
        if kind == "FD":
            z = a / h
            return z, [-z, -z * dh / h]
        z = a * h
        return z, [-z, a * dh]
    if kind == "GI":
        z = 1 / (p * np.sqrt(q + jw))
        return z, [-z, -0.5 * z * q / (q + jw)]
    raise ValueError("未知阻抗元件")


def num(value, what):
    try:
        x = float(value)
        if math.isfinite(x) and not isinstance(value, bool):
            return x
    except (ValueError, TypeError, OverflowError):
        pass
    raise ValueError(what + " 需要有限数值")


def integer(value, what, low=0, high=99):
    x = num(value, what)
    if x != int(x) or not low <= x <= high:
        raise ValueError(f"{what} 需要 {low} 至 {high} 的整数")
    return int(x)


def normalize(model):
    if not isinstance(model, dict) or model.get("law", "ideal") not in LAWS:
        raise ValueError("请选择电路计算公式")
    el = model.get("elements")
    if not isinstance(el, list) or not 1 <= len(el) <= 24:
        raise ValueError("需要 1 至 24 个元件")
    out = []
    names = set()
    for e in el:
        if not isinstance(e, dict) or e.get("kind") not in ELEMENTS:
            raise ValueError("电路内含未知元件")
        name = str(e.get("name", "")).strip()
        if not re.fullmatch(r"[\w.·-]{1,24}", name) or name.casefold() in names:
            raise ValueError("每个元件需要唯一名称，可用中英文、数字、点、短横线或下划线")
        names.add(name.casefold())
        kind = e["kind"]
        a, b = (integer(e.get(k), name + " 端点") for k in "ab")
        if a == b:
            raise ValueError(name + " 两端相连，已被短路")
        pars = ELEMENTS[kind][1]
        d = dict(name=name, kind=kind, a=a, b=b)
        for field, col in [("values", 2), ("lower", 3), ("upper", 4), ("fixed", None)]:
            arr = e.get(field, [p[col] if col else False for p in pars])
            if not isinstance(arr, (list, tuple)) or len(arr) != len(pars):
                raise ValueError(name + " 参数数量错误")
            if field == "fixed":
                if any(not isinstance(x, bool) for x in arr):
                    raise ValueError(name + " 锁定状态错误")
                d[field] = list(arr)
            else:
                d[field] = [num(x, name + " · " + p[0]) for p, x in zip(pars, arr)]
        for p, x, lo, hi in zip(pars, d["values"], d["lower"], d["upper"]):
            if not (1e-18 <= lo <= x <= hi <= 1e18 and lo < hi):
                raise ValueError(f"{name} · {p[0]} 请设置相异、为正的上下限，并把初值放在范围内")
            if p[0] in ("n", "α") and hi > 1:
                raise ValueError(name + " 指数上限须 ≤ 1")
        if "pos" in e:
            if not isinstance(e["pos"], (list, tuple)) or len(e["pos"]) != 2:
                raise ValueError("元件位置错误")
            d["pos"] = [integer(x, "图面位置", 0, 10000) for x in e["pos"]]
        out.append(d)
    return dict(law=model.get("law", "ideal"), elements=out)


def _routes(elements):
    # Require every edge to participate in at least one simple terminal path.
    adj = {}
    for i, e in enumerate(elements):
        a, b = e["a"], e["b"]
        adj.setdefault(a, []).append((b, i, 1))
        adj.setdefault(b, []).append((a, i, -1))

    def paths(s, t, seen, graph):
        if s == t:
            yield []
            return
        for b, i, sign in graph.get(s, ()):
            if b not in seen:
                for tail in paths(b, t, seen | {b}, graph):
                    yield [(i, sign)] + tail

    used = set()
    for route in paths(1, 0, {1}, adj):
        used.update(i for i, _ in route)
        if len(used) == len(elements):
            break
    if not used:
        raise ValueError("电路断开，端口 1 与 0 之间没有通路")
    if len(used) < len(elements):
        raise ValueError(
            "悬空或旁路元件 · " + "、".join(e["name"] for i, e in enumerate(elements) if i not in used)
        )
    # A spanning tree gives a unit-current path and an independent cycle basis.
    tree = {}
    loops = []
    for i, e in enumerate(elements):
        a, b = e["a"], e["b"]
        route = next(paths(b, a, {b}, tree), None)
        if route is None:
            tree.setdefault(a, []).append((b, i, 1))
            tree.setdefault(b, []).append((a, i, -1))
        else:
            loops.append(route + [(i, 1)])
    basis = np.zeros((len(loops) + 1, len(elements)))
    for j, route in enumerate([next(paths(1, 0, {1}, tree))] + loops):
        for i, v in route:
            basis[j, i] = v
    return basis


class Circuit:
    def __init__(self, model):
        self.model = normalize(model)
        self.parts = self.model["elements"]
        self.basis = _routes(self.parts)
        self.params = [
            (i, j, label, unit)
            for i, e in enumerate(self.parts)
            for j, (label, unit, *_) in enumerate(ELEMENTS[e["kind"]][1])
        ]
        self.free = np.array([not self.parts[i]["fixed"][j] for i, j, *_ in self.params])
        self.p0 = np.log(self.values("values")[self.free])
        self.bounds = tuple(np.log(self.values(key)[self.free]) for key in ("lower", "upper"))

    def values(self, key):
        return np.asarray([e[key][j] for e in self.parts for j in range(len(e["values"]))], float)

    def unpack(self, p):
        v = self.values("values")
        if p is not None:
            v[self.free] = np.exp(np.clip(p, *self.bounds))
            v = np.clip(v, self.values("lower"), self.values("upper"))
        return v

    def update(self, p):
        out = deepcopy(self.model)
        for (i, j, *_), v in zip(self.params, self.unpack(p)):
            out["elements"][i]["values"][j] = float(v)
        return out

    def solve(self, f, p=None, derivative=False):
        f = np.asarray(f, dtype=float)
        if f.ndim != 1 or not len(f) or not np.all((f >= 1e-12) & (f <= 1e15)):
            raise ValueError("频率须为 1e-12 至 1e15 Hz 内的正数")
        v = self.unpack(p)
        jw = 2j * np.pi * f
        zs = []
        dz = []
        k = 0
        for e in self.parts:
            z, d = element(e["kind"], jw, v[k:], self.model["law"])
            zs.append(z)
            dz.extend(d)
            k += len(d)
        z = np.array(zs).T
        path, loops = self.basis[0], self.basis[1:]
        if len(loops):
            # KVL on each loop. Scale the system to handle wide frequency ranges.
            pieces = []
            for low in range(0, len(z), 4096):
                zz = z[low : low + 4096]
                h = (zz[:, None, :] * loops) @ loops.T
                scale = 1 / np.sqrt(np.abs(zz) @ (loops**2).T)
                rhs = -((zz * path) @ loops.T) * scale
                try:
                    currents = (
                        np.linalg.solve(h * scale[:, :, None] * scale[:, None, :], rhs[..., None])[..., 0]
                        * scale
                    )
                except np.linalg.LinAlgError:
                    raise ValueError("存在无损谐振或参数跨度过大，无法求解电路") from None
                pieces.append(path + currents @ loops)
            branch = np.concatenate(pieces)
        else:
            branch = np.broadcast_to(path, z.shape)
        # Port power under unit current. No conjugation in a reciprocal network.
        gain = branch**2
        ans = np.sum(gain * z, axis=1)
        if not np.isfinite(ans).all():
            raise ValueError("电路在所选频率下没有有限解")
        if derivative:
            # Sensitivity to each branch impedance equals its current squared.
            jj = np.array([d * gain[:, i] for (i, *_), d in zip(self.params, dz)]).T
            return ans, jj[:, self.free]
        return ans


def grid(high=1e5, low=0.01, density=12):
    high, low = num(high, "最高频率"), num(low, "最低频率")
    density = integer(density, "每十倍频程点数", 1, 200)
    if not 1e-12 <= low < high <= 1e15:
        raise ValueError("请按从高到低设置正频率，范围 1e-12 至 1e15 Hz")
    intervals = max(1, math.ceil(math.log10(high / low) * density - 1e-10))
    return np.geomspace(high, low, intervals + 1)


def selection(f, o):
    low = num(o["low"] if o.get("low") not in ("", None) else min(f), "最低频率")
    high = num(o["high"] if o.get("high") not in ("", None) else max(f), "最高频率")
    if not 0 < low <= high:
        raise ValueError("请检查拟合频率范围")
    used = (f >= low) & (f <= high)
    skip = str(o.get("skip", "")).strip()
    if skip:
        for group in re.split(r"[,，;；\s]+", skip):
            m = re.fullmatch(r"(\d+)(?:[-–](\d+))?", group)
            if not m:
                raise ValueError("排除点请按原始点号填写，如 1,3-5")
            i, j = int(m[1]), int(m[2] or m[1])
            if not 1 <= i <= j:
                raise ValueError("排除点号从 1 开始，请按升序填写")
            if j > len(f) and not o.get("partial"):
                raise ValueError("排除点号超过谱的长度")
            used[i - 1 : j] = False
    return used


def spectrum(item):
    name, (kind, x, y, f) = item
    if kind != "Z" or f is None or len(x) != len(f) or len(y) != len(x) or len(x) < 1:
        raise ValueError("请选择含频率列的交流阻抗谱")
    z = np.asarray(x, float) - 1j * np.asarray(y, float)
    f = np.asarray(f, float)
    if not (np.isfinite(z).all() and np.isfinite(f).all() and np.min(f) > 0):
        raise ValueError("请检查阻抗值与频率，频率不能为零或负数")
    return name, f, z


def weights(z, kind):
    if kind not in WEIGHTS:
        raise ValueError("不支持的权重")
    scale = max(float(np.max(np.abs(z))), 1e-20)
    if kind == "unit":
        return np.ones(2 * len(z)) / scale
    if kind == "modulus":
        return 1 / np.maximum(np.tile(np.abs(z), 2), 1e-8 * scale)
    return 1 / np.maximum(np.abs(np.r_[z.real, z.imag]), 1e-5 * scale)


def _diffusion_arc_seed(f, z, rs):
    """Prefer an evident arc over a low-frequency diffusion tail for initial values.

    This is a conservative starting-value heuristic for the two Randles+W
    presets, not a mechanism classifier. With no resolved peak, preserve the
    whole-spectrum fallback. Sorting is local and never mutates observations.
    """
    if len(f) < 7 or len(np.unique(f)) != len(f):
        return None
    from scipy.signal import find_peaks

    order = np.argsort(-f, kind="stable")
    h = -z.imag[order]
    # A robust second-difference roughness estimate is deliberately stricter
    # than a height threshold alone on noisy monotonic diffusion tails. It is
    # only an initial-guess gate, not a measurement uncertainty estimate.
    curvature = np.diff(h, 2)
    roughness = float(np.median(np.abs(curvature - np.median(curvature)))) / (0.67449 * np.sqrt(6))
    peaks, info = find_peaks(h, prominence=(None, None), width=(2, None))
    candidates = [
        (float(prom), int(j))
        for j, prom in zip(peaks, info["prominences"], strict=True)
        if h[j] > 0 and prom >= max(0.08 * h[j], 5 * roughness)
    ]
    if not candidates:
        return None
    j = order[max(candidates)[1]]
    # For a simple R||C arc, 2(Re(Z_peak)-Rs) and 2(-Im Z_peak)
    # both estimate Rct. The depressed arc need not attain Rct/2 in Im.
    # Use these only as order-of-magnitude estimates, with the user's
    # original parameter bounds still enforced by estimate().
    width = max(2 * float(-z.imag[j]), 2 * float(z.real[j] - rs), 0.01)
    return width, float(f[j])


def estimate(item, key="rc"):
    """Initial values only. Avoid inferring a unique mechanism from a spectrum."""
    _, f, z = spectrum(item)
    if len(z) < 3:
        raise ValueError("估计初值至少需要 3 点")
    model = normalize(preset(key))
    rs = max(float(z.real.min()), 0.001)
    width = max(float(z.real.max() - rs), 2 * float((-z.imag).max()), 0.01)
    fs = float(f[np.argmin(z.imag)])
    if key in ("rw", "rqw") and (arc := _diffusion_arc_seed(f, z, rs)) is not None:
        width, fs = arc
    for e in model["elements"]:
        q = e["name"]
        if q == "Rs":
            x = rs
        elif q == "Rct":
            x = width
        elif q == "Cdl":
            x = 1 / (width * 2 * np.pi * fs)
        elif q == "Qdl":
            x = 1 / (width * (2 * np.pi * fs) ** e["values"][1])
        else:
            continue
        e["values"][0] = float(np.clip(x, e["lower"][0], e["upper"][0]))
    return model


def fit(item, model, opts=None, notify=None, cancel=None):
    """Complex nonlinear least squares in bounded log parameters with analytic Jacobian."""
    opts = opts or {}
    c = Circuit(model)
    _, f, z = spectrum(item)
    used = selection(f, opts)
    f, z = f[used], z[used]
    k = len(c.p0)
    if not k:
        raise ValueError("所有参数均已锁定，可直接查看模拟结果")
    if 2 * len(f) <= k or len(np.unique(f)) * 2 < k:
        raise ValueError("有效频点不足，请扩大频段或锁定部分参数")
    if len(f) > 50000:
        raise ValueError("单次拟合最多 50000 个频点，请缩小频率范围")
    w = weights(z, opts.get("weight", "modulus"))
    starts = integer(opts.get("starts", 1), "初值组数", 1, 8)
    limit = integer(opts.get("limit", 350), "每组迭代上限", 4, 3000)
    rng = np.random.default_rng(660)
    best = None
    count = 0
    record = math.inf
    for attempt in range(starts):
        cache = {}

        def fun(p):
            nonlocal count, record
            if cancel is not None and cancel.is_set():
                raise InterruptedError("已停止拟合，保留原参数")
            if "p" not in cache or not np.array_equal(p, cache["p"]):
                pred, j = c.solve(f, p, True)
                d = pred - z
                r = w * np.r_[d.real, d.imag]
                jac = w[:, None] * np.vstack((j.real, j.imag))
                cache.update(p=p.copy(), r=r, j=jac)
                count += 1
                score = float(np.mean(r * r) ** 0.5)
                if score < record:
                    record = score
                if notify:
                    notify(
                        dict(
                            attempt=attempt + 1,
                            count=count,
                            score=score,
                            best=record,
                            values=c.unpack(p).tolist(),
                        )
                    )
            return cache["r"]

        def jac(p):
            fun(p)
            return cache["j"]

        x = c.p0.copy()
        if attempt:
            lo, hi = c.bounds
            delta = np.minimum(0.22 * (hi - lo), 2.25)
            x = np.clip(x + rng.normal(size=k) * delta, lo + 1e-7 * (hi - lo), hi - 1e-7 * (hi - lo))
        r = least_squares(
            fun,
            x,
            jac=jac,
            bounds=c.bounds,
            max_nfev=limit,
            method="trf",
            x_scale="jac",
            ftol=1e-11,
            xtol=1e-11,
            gtol=1e-12,
        )
        if r.success and (best is None or r.cost < best.cost):
            best = r
        if r.cost < 1e-23:
            break
    if best is None:
        raise ValueError("已到迭代上限，未收敛。请检查初值和所选频段")
    if cancel is not None and cancel.is_set():
        raise InterruptedError("已停止拟合，保留原参数")
    return dict(
        model=c.update(best.x),
        attempts=attempt + 1,
        count=count,
        score=float(np.sqrt(best.cost / len(f))),
    )


def diagnostics(c, f, z, options, with_errors):
    included = selection(f, options)
    n = int(np.count_nonzero(included))
    if not n:
        raise ValueError("当前频段没有可用数据")
    pred, j = c.solve(f, derivative=True)
    d = pred - z
    w = weights(z[included], options.get("weight", "modulus"))
    jj = j[included]
    jac = w[:, None] * np.vstack((jj.real, jj.imag))
    delta = d[included]
    r = w * np.r_[delta.real, delta.imag]
    norm = float(np.linalg.norm(r))
    rmse = float(np.sqrt(np.mean(np.abs(delta) ** 2) / 2))
    k = len(c.p0)
    dof = 2 * n - k
    warning = []
    errors = [None] * len(c.params)
    rank = 0
    cond = None
    if k:
        _, s, vt = np.linalg.svd(jac, full_matrices=False)
        rank = int(np.count_nonzero(s > max(1e-14, s[0] * 1e-10)))
        if rank < k or dof <= 0:
            warning.append("参数不可独立确定，请锁定部分参数或扩大频段")
        else:
            cond = float(s[0] / s[-1])
            if cond >= 1e6:
                warning.append("参数相关性高，误差估计可能不可靠")
            near = np.minimum(c.p0 - c.bounds[0], c.bounds[1] - c.p0) < 1e-4
            if any(near):
                warning.append("存在贴近上下限的参数")
            if with_errors and cond < 1e6 and not any(near):
                err = np.sqrt(np.sum((vt.T / s) ** 2, axis=1)) * norm / np.sqrt(dof) * np.exp(c.p0)
                for i, v, edge in zip(np.flatnonzero(c.free), err, near):
                    if not edge and np.isfinite(v):
                        errors[i] = float(v)
    params = []
    for ii, (i, a, label, unit) in enumerate(c.params):
        e = c.parts[i]
        params.append(
            dict(
                name=e["name"],
                kind=e["kind"],
                a=e["a"],
                b=e["b"],
                label=label,
                unit=unit,
                value=e["values"][a],
                fixed=e["fixed"][a],
                lower=e["lower"][a],
                upper=e["upper"][a],
                se=errors[ii],
            )
        )
    if c.model["law"] == "chi21" and any(e["kind"] == "CD" for e in c.parts):
        warning.append("CD 复现旧版，τ 仅进入相位")
    info = dict(
        n=n,
        total=len(f),
        rmse=rmse,
        weighted=norm / np.sqrt(2 * n),
        rank=rank,
        free=k,
        parameters=params,
        warning=warning,
        condition=cond,
    )
    return pred, included, info


class ImpedanceRows(list):
    def __init__(self):
        super().__init__()
        self.details = []
        self.spectra = []
        self.styles = []


def evaluate(items, options):
    view = options.get("view", "nyquist")
    labels = {
        "nyquist": ("Z′ (Ω)", "−Z″ (Ω)"),
        "bode": ("Frequency (Hz)", "|Z| (Ω)"),
        "phase": ("Frequency (Hz)", "−Phase angle (°)"),
        "residual": ("Frequency (Hz)", "Residual (Ω)"),
        "relative": ("Frequency (Hz)", "(Model − data) / |Z| (%)"),
    }
    if view not in labels:
        raise ValueError("请选择阻抗视图")
    c = Circuit(options["model"])
    notes = []
    rows = ImpedanceRows()
    for item in items:
        name, f, z = spectrum(item)
        pred, used, info = diagnostics(c, f, z, options, bool(options.get("fitted")) and len(items) == 1)
        info["file"] = str(name)
        rows.details.append(info)
        rows.spectra.append((name, f, z, pred, used))

        def add(n, arr, mask, style):
            ff = f[mask]
            zz = arr[mask]
            if not len(ff):
                return
            if view == "nyquist":
                data = zz.real, -zz.imag, ff
            elif view == "bode":
                data = ff, np.abs(zz), None
            else:
                data = ff, -np.angle(zz, deg=True), None
            rows.append((n, *data))
            rows.styles.append(style)

        order = np.argsort(-f, kind="stable")
        if view in ("relative", "residual"):
            # The residual plot and fitting diagnostics share the selected
            # points. An excluded invalid measurement must not prevent the
            # user from inspecting the relative residuals of valid points.
            included = z[used]
            d = pred[used] - included
            if view == "relative":
                magnitude = np.abs(included)
                zero = magnitude == 0
                if np.any(zero):
                    points = np.flatnonzero(used)[zero] + 1
                    shown = "、".join(str(i) for i in points[:5]) + (" …" if len(points) > 5 else "")
                    raise ValueError(
                        f"纳入的零阻抗点（原始点号 {shown}）无法计算相对残差，请排除这些点或查看 Ω 残差"
                    )
                d = d * 100 / magnitude
            for label, v in [(" Re", d.real), (" Im", d.imag)]:
                rows.append((str(name) + label, f[used], v, None))
                rows.styles.append("residual")
        else:
            add(str(name), z, used, "observed")
            add(str(name) + " excluded", z, ~used, "excluded")
            add(str(name) + " fit", pred, order, "prediction" if options.get("fitted") else "model")
        notes.append(
            f"{name} · {info['n']}/{len(f)} 点 · RMSE {info['rmse']:.5g} Ω · 有效秩 {info['rank']}/{info['free']}"
        )
        notes.extend(info["warning"])
    notes.append(LAWS[c.model["law"]] + " · " + WEIGHTS[options.get("weight", "modulus")])
    return labels[view], rows, notes
