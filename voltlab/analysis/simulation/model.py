"""Conservative 1-D CV model with implicit electrode fluxes and bulk reactions.

Expanding control volumes around the surface node. BDF2, restarted with a
backward Euler step at each potential vertex, implicit mass-action Jacobian.
SciPy banded LU for nonlinear steps, cached sparse LU for linear transport.
The model and results are independent of CHI executables and equipment.
"""

import math

import numpy as np
from scipy.linalg import solve_banded
from scipy.optimize import brentq
from scipy.sparse import csc_matrix, diags, identity, kron
from scipy.sparse.linalg import splu

from voltlab.analysis.simulation.chemistry import F, Network, validate

GRIDS = {"fast": (1.16, 0.10, 0.0035), "normal": (1.085, 0.032, 0.0015), "fine": (1.045, 0.014, 0.00055)}
MAX_TICKS = 100000
MAX_SAMPLES = 50000


def potential(o):
    pos = o["positive"]
    here = o["init"]
    count = 0
    runs = []
    for _ in range(o["segments"]):
        end = o["high"] if pos else o["low"]
        steps = max(1, math.ceil(abs(end - here) / o["step"] - 1e-6))
        count += steps
        if count > MAX_SAMPLES:
            raise ValueError("模拟输出超过 50,000 点，请缩短扫描或增大采样间隔")
        runs.append(np.linspace(here, end, steps + 1)[1:])
        here = end
        pos = not pos
    if count < 3:
        raise ValueError("至少需要三个模拟采样点")
    return np.concatenate(runs)


def mesh(net, tick, total, grid):
    if net.surface:
        return np.zeros(1), np.ones(1), csc_matrix((1, 1))
    growth, size, _ = GRIDS[grid]
    first = size * math.sqrt(net.d.min() * tick)
    length = 8 * math.sqrt(net.d.max() * total)
    n = int(math.ceil(math.log1p(length * (growth - 1) / first) / math.log(growth)))
    if n > 1200:
        raise ValueError("扩散长度跨度过大，请检查扩散系数或降低精度")
    steps = first * growth ** np.arange(n)
    x = np.r_[0.0, np.cumsum(steps)]
    widths = (np.r_[0.0, steps] + np.r_[steps, 0.0]) * 0.5
    left = 1 / (widths[1:] * steps)
    right = 1 / (widths[:-1] * steps)
    main = -np.r_[0.0, left] - np.r_[right, 0.0]
    return x, widths, diags([left, main, right], [-1, 0, 1], format="csc")


class Stage:
    def __init__(self, model, h):
        self.net = net = model.net
        self.h = h
        self.b = n = net.count
        self.m = m = len(model.distance)
        self.cols = np.arange(m) * n
        self.cells = nodes = m * n
        probe = np.zeros((nodes, len(net.et)))
        probe[:n] = h / model.widths[0] * net.matrix
        a = identity(nodes, format="csc") - h * model.linear
        if not model.nonlin:
            lu = splu(a)
            self.direct = lu.solve
            self.response = self.direct(probe)
        else:
            coo = a.tocoo()
            self.band = np.zeros((n * 2 + 1, nodes))
            self.band[n + coo.row - coo.col, coo.col] = coo.data
            self.probe = probe
            self.direct = None
        self.reactions = model.nonlin

    def linearize(self, prev, rhs):
        # For a quadratic rate g(y) = J(y)y/2, the Newton RHS is rhs - h*g.
        out = rhs.copy()
        bands = self.band.copy()
        n = self.b
        for i, j, k, column in self.reactions:
            factor = k * self.h
            indices = self.cols
            xi = prev[i::n]
            xj = prev[j::n]
            for row, coef in column:
                rate = coef * factor
                out[row::n] -= rate * xi * xj
                bands[n + row - i, indices + i] -= rate * xj
                bands[n + row - j, indices + j] -= rate * xi
        result = solve_banded(
            (n, n),
            bands,
            np.column_stack((out, self.probe)),
            overwrite_ab=True,
            overwrite_b=True,
            check_finite=False,
        )
        return result[:, 0], result[:, 1:]


class Solver:
    def __init__(self, net, tick, total):
        self.net = net
        o = net.o
        self.distance, self.widths, diff = mesh(net, tick, total, o["grid"])
        self.current_factor = F * o["area"] * (1.0 if net.surface else 0.001)
        n = net.count
        self.n = n
        self.cap = o["cdl"] * 1e-6
        self.ru = o["ru"]
        self.states = {}
        self.nonlin = []
        self.scale = net.c.sum()
        linear = np.zeros((n, n))
        for lhs, rhs, k, p, j in net.mass:
            for group, factor in ((lhs, k), (rhs, -p)):
                if not factor:
                    continue
                v = net.stoich[:, j]
                if len(group) == 1:
                    linear[:, group[0]] += factor * v
                else:
                    self.nonlin.append((*group, factor, [(i, x) for i, x in enumerate(v) if x]))
        self.linear = kron(diff, diags(net.d), format="csc") + kron(
            identity(len(self.distance)), linear, format="csc"
        )
        self.ox, self.red, self.ko, self.e0, self.alpha, _ = zip(*net.et)
        self.ko = np.array(self.ko)
        self.e0 = np.array(self.e0)
        self.alpha = np.array(self.alpha)
        self.cols = np.arange(len(self.e0))
        self.single = len(self.e0) == 1

    def stage(self, h):
        key = float("%.11g" % h)
        if key not in self.states:
            if len(self.states) >= 12:
                self.states.pop(next(iter(self.states)))
            self.states[key] = Stage(self, h)
        return self.states[key]

    def electrode(self, e, a, v):
        # Dividing each BV equation by its fastest exponential avoids overflow
        # and cancellation at large overpotentials / high k0.
        if self.single:
            eta = self.net.f * (e - self.e0[0])
            i, j = self.ox[0], self.red[0]
            if eta > 0:
                x = math.exp(-eta)
                inverse = math.exp((self.alpha[0] - 1) * eta) / self.ko[0]
                return (x * a[i] - a[j]) / (inverse + v[j, 0] - x * v[i, 0])
            x = math.exp(eta)
            inverse = math.exp(self.alpha[0] * eta) / self.ko[0]
            return (a[i] - x * a[j]) / (inverse + x * v[j, 0] - v[i, 0])
        eta = (e - self.e0) * self.net.f
        p = np.zeros((len(self.ox), self.n))
        p[self.cols, self.ox] = np.exp(np.minimum(-eta, 0))
        p[self.cols, self.red] = -np.exp(np.minimum(eta, 0))
        h = -p @ v[: self.n]
        h[self.cols, self.cols] += np.exp(self.alpha * eta - np.maximum(eta, 0)) / self.ko
        return np.linalg.solve(h, p @ a[: self.n])

    def reaction(self, e, history, h, a, v):
        ru = self.ru
        r = ru * self.cap / h

        def residual(surface):
            q = self.electrode(surface, a, v)
            return (
                surface
                - e
                + r * (surface - history)
                - ru * self.current_factor * (q if self.single else sum(q))
            )

        if ru:
            lo, hi = min(e, history, -10) - 1, max(e, history, 10) + 1
            if residual(lo) * residual(hi) > 0:
                raise ValueError("界面电位求解超出范围，请核对 Ru、浓度和速率")
            u = brentq(residual, lo, hi, xtol=1e-12)
        else:
            u = e
        q = self.electrode(u, a, v)
        if self.single:
            return a + v[:, 0] * q, u, self.current_factor * q
        return a + v @ q, u, self.current_factor * float(q.sum())

    def advance(self, e, history, h, rhs, old):
        stage = self.stage(h)
        if stage.direct:
            return self.reaction(e, history, h, stage.direct(rhs), stage.response)
        trial = old
        for _ in range(18):
            start, v = stage.linearize(trial, rhs)
            update, u, current = self.reaction(e, history, h, start, v)
            delta = abs(update - trial).max()
            if delta <= self.scale * 5e-10:
                return update, u, current
            if not np.isfinite(delta):
                break
            if update.min() < -self.scale * 1e-6:
                update = np.maximum(0.0, (trial + update) * 0.5)
            trial = update
        raise ArithmeticError("二级反应未收敛，请调高精度或检查速率常数")


def trajectory(o, axis=None, rate=None):
    if axis is None:
        e = potential(o)
        origin = o["init"]
        rate = o["rate"]
    else:
        e = np.asarray(axis, float)
        if e.ndim != 1 or not 3 <= len(e) <= MAX_SAMPLES or not np.isfinite(e).all() or max(abs(e)) > 20:
            raise ValueError("CV 拟合需要 3 到 50,000 个有效电位点")
        if rate is None or not math.isfinite(rate) or not 1e-6 <= rate <= 2e4:
            raise ValueError("请选择有明确扫速的曲线，或输入扫速")
        origin = float(e[0] - (e[1] - e[0]))
    dv = np.diff(e, prepend=origin)
    if np.any(abs(dv) < 1e-10):
        raise ValueError("相邻电位点重合，无法推断时间。请检查扫描顺序和电位精度")
    duration = abs(dv) / rate
    sub = np.maximum(1, np.ceil(abs(dv) / GRIDS[o["grid"]][2] - 1e-7)).astype(int)
    if sub.sum() > MAX_TICKS:
        raise ValueError("内部时间步超过 100,000，请缩短扫描或调整精度")
    return e, origin, dv, duration, sub


def simulate(doc, axis=None, rate=None, *, capture=True, cancel=None, progress=None):
    o = validate(doc)
    e, origin, dv, duration, sub = trajectory(o, axis, rate)
    ticks = duration / sub
    net = Network(o)
    c = net.at_equilibrium(e[0] if axis is not None else origin) if o["equilibrium"] else net.c.copy()
    solver = Solver(net, float(min(ticks)), float(sum(duration)))
    n = net.count
    z = np.tile(c, len(solver.distance))
    previous = z
    maxjump = np.max(abs(dv))
    internal = prior = origin
    out = np.empty((len(e), 3))
    sample = np.empty((len(e), n)) if capture else None
    keep = np.unique(np.linspace(0, len(e) - 1, min(121, len(e)), dtype=int)) if capture else []
    snapshots = []
    k = 0
    old = None
    last_step = 0.0
    for i, (end, change, count, dt) in enumerate(zip(e, dv, sub, ticks)):
        if i % 16 == 0:
            if cancel is not None and cancel.is_set():
                raise InterruptedError("已停止 CV 计算")
            if progress is not None:
                progress(i, len(e))
        for j in range(count):
            if j % 128 == 127 and cancel is not None and cancel.is_set():
                raise InterruptedError("已停止 CV 计算")
            potential_here = end - change * (count - j - 1) / count
            restart = j == 0 and (i == 0 or change * last_step < 0 or abs(dt - old) > 1e-5 * dt)
            if restart:
                history = internal
                h = dt
                rhs = z
            else:
                h = dt * 2 / 3
                history = (4 * internal - prior) / 3
                rhs = (4 * z - previous) / 3
            new, actual, far = solver.advance(potential_here, history, h, rhs, z)
            if not np.isfinite(far + actual) or not np.isfinite(new).all():
                raise ArithmeticError("模拟数值溢出，请核对机理、单位和扫描范围")
            if new.min() < -solver.scale * 2e-6:
                # Monotonic fallback after a stiff transient.
                h, history = dt, internal
                new, actual, far = solver.advance(potential_here, history, h, z, z)
            if new.min() < -solver.scale * 2e-6 or new.max() > solver.scale * 1e6:
                raise ArithmeticError("浓度越界，请检查物种守恒和时间步长")
            previous, z = z, new
            prior, internal = internal, actual
            last_step, old = change, dt
        capacitive = -solver.cap * ((actual - history) / h if solver.ru else change / duration[i])
        out[i] = actual, far, capacitive
        if capture:
            sample[i] = z[:n]
            if k < len(keep) and keep[k] == i:
                snapshots.append(z.reshape(-1, n).copy())
                k += 1
    scale = 1 if o["sign"] == "cathodic" else -1
    applied, far, capacitive = out.T
    far = far * scale
    capacitive = capacitive * scale
    ref = net.f * (rate or o["rate"])
    factor = solver.current_factor * sum(c) * (ref if net.surface else math.sqrt(max(net.d) * ref))
    if not math.isfinite(factor) or factor <= 0:
        raise ValueError("无量纲电流标度无效，请检查初始浓度")
    notes = []
    if net.derived:
        notes.append("按热力学循环推算了 " + str(len(net.derived)) + " 个参数")
    if maxjump > 0.005:
        notes.append("采样较稀，峰位与峰高精度可能受限")
    return dict(
        e=e,
        t=np.cumsum(duration),
        u=applied,
        far=far,
        cap=capacitive,
        i=far + capacitive,
        settings=o,
        derived=net.derived,
        initial=c,
        factor=factor,
        profiles=np.asarray(snapshots),
        surface=sample,
        keep=keep,
        distance=solver.distance,
        widths=solver.widths,
        notes=notes,
        steps=int(sub.sum()),
    )
