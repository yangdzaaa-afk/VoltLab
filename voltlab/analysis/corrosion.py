"""Tafel branch regression, Stern–Geary and material loss, independent SI implementation.

The legacy mode emulates the numerics only, including how 21.02 searches alternate
potential ranges. Undefined or non-finite regressions are never reported as rates.
"""

import math

import numpy as np

from voltlab.analysis.quantitation.calibration import line, scalar, single


def segments(x):
    x = np.asarray(x, float)
    step = np.diff(x)
    up = np.flatnonzero(step != 0)
    turns = up[1:][np.sign(step[up[1:]]) != np.sign(step[up[:-1]])]
    ends = [0, *turns.tolist(), len(x)]
    return list(zip(ends, ends[1:]))


def millivolt(x):
    h = single(0.001)
    return single(math.trunc(single(x) / h + math.copysign(h, x)) / 1000)


def slices(x, low, high):
    upward = x[-1] > x[0]
    order = x if upward else x[::-1]
    i, j = np.searchsorted(order, [low, high])
    if j < len(x) and order[j] == high:
        j = np.searchsorted(order, high, "right")
    if not upward:
        i, j = len(x) - j, len(x) - i
    if j - i < 3:
        raise ValueError("拟合区间少于 3 个采样点，请检查采样间隔、分段和范围")
    return int(i), int(j)


class Tafel:
    def __init__(self, x, y, limits=None, legacy=True):
        self.legacy = legacy
        self.f = single if legacy else float
        self.x = x = single(x) if legacy else np.asarray(x, float)
        self.y = y = single(y) if legacy else np.asarray(y, float)
        if x.shape != y.shape or x.ndim != 1 or len(x) < 6 or not np.isfinite(x + y).all():
            raise ValueError("请使用至少 6 点的完整电位、电流数据")
        diff = np.diff(x)
        if not (np.all(diff >= 0) or np.all(diff <= 0)) or not np.any(diff):
            raise ValueError("每一段必须沿一个方向扫描")
        if limits is None:
            limits = (x[0], x[-1])
        self.low, self.high = sorted(map(self.f, limits))
        if self.high - self.low <= 0.01:
            raise ValueError("扫描范围太窄，无法计算腐蚀参数")
        index = int(np.argmin(abs(y)))
        self.eq = float(x[index])
        if legacy and -0.00051 < self.eq < 0:
            self.eq = 0.0
        self.cross = bool(y.max() >= 0 >= y.min() and y.max() > y.min())
        self.log = np.log10(np.where(y == 0, single(1e-15), np.abs(y)))
        self.steps = []

    def defaults(self, span=0.06, fit=False):
        span = self.f(scalar(span, "区间宽度", 0.01))
        if span > 0.5:
            raise ValueError("单侧拟合宽度请设在 10 至 500 mV")
        f, e, h = self.f, self.eq, self.f(0.06)
        a, c = None, None
        margin = 0.08 if fit else 0.09
        if e + margin < self.high:
            a = (f(e + h), min(f(e + h + span), self.high))
        if e - margin > self.low:
            c = (max(f(e - h - span), self.low), f(e - h))
        return a, c

    def clip(self, pair):
        if pair is None:
            return None
        d = self.f(0.002) if self.legacy else 0.0
        return tuple(self.f(max(self.low + d, min(self.high - d, v))) for v in sorted(pair))

    def side(self, pair):
        f = self.f
        lo, hi = map(millivolt, pair) if self.legacy else pair
        i, j = slices(self.x, lo, hi)
        y = self.log[i:j]
        if not self.legacy and np.any(self.y[i:j] == 0):
            raise ValueError("拟合范围含零电流，请移开区间端点")
        m, b, r = line(self.x[i:j], y, legacy=self.legacy)
        if not m or r is None:
            raise ValueError("对数电流没有有效斜率，请更换拟合范围")
        return dict(
            i=i,
            j=j - 1,
            n=j - i,
            m=m,
            b=b,
            r2=r * r,
            intercept=f(m * self.eq + b),
            lo=lo,
            hi=hi,
            beta=f(1 / abs(m)),
            actual=[float(self.x[i]), float(self.x[j - 1])],
        )

    def optimize(self, a, c, fix_a, fix_c):
        if not (a and c and self.cross):
            raise ValueError("Fit 需要过零的扫描，平衡电位两边各需超过 80 mV")

        def extrapolate(w):
            self.steps.append(w)
            return self.side(w)["intercept"]

        f = self.f
        origin = (c, a)
        values = [extrapolate(c), extrapolate(a)]
        initial = values[1] > values[0]
        state = initial
        # Move the lower extrapolation outwards, halving the distance after
        # each comparison. If the scan wall is reached before a reversal,
        # restore both intervals and search the opposite side from the start.
        bands = [c, a]
        first = 0 if initial else 1
        if fix_a or fix_c:
            first = 0 if fix_a else 1
        for side in (first, 1 - first):
            if (side and fix_a) or (not side and fix_c):
                break
            bands = list(origin)
            step = f(0.05)
            reversed_once = False
            while True:
                lo, hi = bands[side]
                toward_high = not state
                if toward_high and side and hi >= self.high:
                    break
                if not toward_high and not side and lo <= self.low:
                    break
                backwards = initial != state
                reversed_once |= backwards
                d = step if toward_high else -step
                lo, hi = f(lo + d), f(hi + d)
                if lo < self.low:
                    lo, hi = self.low, f(self.low + hi - lo)
                if hi > self.high:
                    lo, hi = f(self.high - hi + lo), self.high
                bands[side] = (lo, hi)
                values[side] = extrapolate(bands[side])
                state = values[1] > values[0]
                if step <= f(0.002):
                    break
                step = f(step / 2)
            if reversed_once or fix_a or fix_c:
                break
            values = [self.side(w)["intercept"] for w in origin]
            state = initial
        return bands[1], bands[0]

    def solve(self, span=0.06, fit=False, anode=None, cathode=None, material=None, eq=None):
        f = self.f
        if eq is not None and (not fit or (anode and cathode)):
            self.eq = f(scalar(eq, "平衡电位"))
        e = self.eq
        if not self.low <= e <= self.high:
            raise ValueError("平衡电位超出所选扫描范围")
        a, c = self.defaults(span, fit)
        if anode:
            a = tuple(sorted(map(f, anode)))
        if cathode:
            c = tuple(sorted(map(f, cathode)))
        if fit and not (anode and cathode):
            a, c = self.optimize(
                self.clip(a) if anode else a, self.clip(c) if cathode else c, bool(anode), bool(cathode)
            )
        for side, w in [("阳极", a), ("阴极", c)]:
            if w is None:
                continue
            if f(w[1] - w[0]) < 0.01 or w[0] < self.low - 1e-7 or w[1] > self.high + 1e-7:
                raise ValueError(side + "区间需在所选扫描内，宽度至少 10 mV")
            if (side == "阳极" and w[0] < e) or (side == "阴极" and w[1] > e):
                raise ValueError(side + "区间跨过平衡电位，请重新指定")
        if not (a or c):
            raise ValueError("没有可用的 Tafel 区间，请手动填写拟合范围")
        a, c = map(self.clip, (a, c))
        out = dict(eq=e, fit=len(self.steps), legacy=self.legacy, flags=[], a=None, c=None)
        flags = out["flags"]
        for k, w, sign in [("a", a, 1), ("c", c, -1)]:
            if w is None:
                continue
            q = out[k] = self.side(w)
            out[k + "l"], out[k + "h"] = w
            out["i" + k], out["j" + k], out["m" + k] = q["i"], q["j"], q["m"]
            side = "阳极" if sign > 0 else "阴极"
            if q["m"] * sign <= 0:
                flags.append(side + "斜率方向异常")
            if q["r2"] < 0.98:
                flags.append(side + "区间线性较弱")
            current = self.y[q["i"] : q["j"] + 1]
            if current.max() >= 0 >= current.min():
                flags.append(side + "拟合区间含零或过零电流")
        if a and c:
            if not self.cross:
                raise ValueError("所选段电流没有过零，无法从双支计算极化电阻")
            i, j = slices(self.x, f(e - f(0.01)), f(e + f(0.01)))
            m, b, r = line(self.x[i:j], self.y[i:j], legacy=self.legacy)
            if not m or r is None:
                raise ValueError("平衡电位附近无有效电流斜率，无法求极化电阻")
            out["linear"] = dict(i=i, j=j - 1, n=j - i, m=m, b=b, r2=r * r)
            out["rp"] = f(1 / abs(m))
            if r * r < 0.98:
                flags.append("平衡点附近线性较弱")
            if self.y[i:j].min() * self.y[i:j].max() > 0:
                flags.append("极化电阻窗口内没有过零点")
            qa, qc = out["a"], out["c"]
            u, v = qa["beta"], qc["beta"]
            constant = f(2.3) if self.legacy else math.log(10.0)
            out["icorr"] = f(u * v / ((u + v) * constant) * abs(m))
            if qa["m"] > 0 > qc["m"]:
                cross = (qc["b"] - qa["b"]) / (qa["m"] - qc["m"])
                h = qa["m"] * cross + qa["b"]
                if math.isfinite(cross) and abs(h) < 200:
                    out.update(cross=cross, intersect=10.0**h)
                    if not c[1] <= cross <= a[0]:
                        flags.append("两直线交点超出两侧间隙")
        else:
            q = out["a"] or out["c"]
            if not self.legacy:
                raise ValueError("精确常数模式需要完整的双侧区间")
            # CHI 21.02 uses the first recorded potential, even on cathodic scans.
            slope = q["m"]
            power = f(slope * float(self.x[0]) + q["b"]) * 2.303
            if abs(power) > 85:
                raise ValueError("单侧外推超出可用数值范围")
            out["icorr"] = f(math.exp(power))
            flags.append("只有单侧，按段首电位外推，未求双支极化电阻")
        if out["icorr"] <= 0:
            raise ValueError("腐蚀电流太小，当前精度无法表示")
        if material:
            area, density, mass, n = tuple(f(scalar(v, "材料参数", 1e-12)) for v in material)
            faraday = 96484 if self.legacy else 96485.33212
            inch = single(2.54) if self.legacy else 2.54
            velocity = f(out["icorr"] / area * mass / (n * faraday * density))
            out.update(
                mil=f(velocity * 60 * 60 * 24 * 365 / inch * 1000),
                ang=f(velocity * 60 * 1.0e8),
                gram=f(out["icorr"] * 3600 / faraday / n * mass),
                mm=velocity * 315360000,
            )
        return out


class Curves(list):
    pass


def read_window(o, k, shift):
    fields = [o.get(k + suffix, "") for suffix in ("Low", "High")]
    if all(v in ("", None) for v in fields):
        return None
    return tuple(scalar(v, "拟合电位上下限") - shift for v in fields)


def calculate(items, o):
    shift = scalar(o.get("shift") or 0, "电位偏移")
    seg = scalar(o.get("corrSegment") or 1, "扫描段号", 1)
    if not seg.is_integer():
        raise ValueError("扫描段号需要正整数")
    seg = int(seg)
    style = o.get("corrStyle", "chi")
    if style not in ("chi", "fit", "exact"):
        raise ValueError("请选择腐蚀计算方式")
    width = scalar(o.get("corrWidth") or 60, "拟合宽度", 10) / 1000
    a = read_window(o, "corrA", shift)
    c = read_window(o, "corrC", shift)
    eq = o.get("corrEq")
    eq = None if eq in ("", None) else scalar(eq, "平衡电位") - shift
    if eq is not None and style == "fit" and not (a and c):
        raise ValueError("Fit 会重新搜索平衡点。手动指定电位请切换到“计算”")
    area = scalar(o.get("area") or 0, "面积", 0)
    material = None
    if o.get("corrRates") == "yes":
        if not area:
            raise ValueError("请先在实验条件中填写暴露面积 / cm²")
        material = [area, o.get("density"), o.get("molarMass"), o.get("electronCount")]
    rows = Curves()
    rows.corrosion = []
    notes = []
    for name, (kind, x, y, _) in items:
        if kind != "E" or getattr(name, "technique", None) not in (None, "", "TAFEL", "LSV", "CV"):
            raise ValueError("请选择 Tafel、LSV 或 CV 极化扫描")
        runs = segments(x)
        if seg > len(runs):
            raise ValueError(f"{name} 当前只有 {len(runs)} 段扫描")
        i, j = runs[seg - 1]
        limits = None
        meta = getattr(name, "metadata", None) or {}
        if (
            getattr(name, "technique", None) == "TAFEL"
            and not o.get("recipe")
            and meta.get("坐标来源") == "原始采样参数"
            and meta.get("每通道点数") == len(x)
        ):
            limits = (meta["起始电位 / V"], meta["终止电位 / V"])
        t = Tafel(x[i:j], y[i:j], limits, style != "exact")
        result = t.solve(width, style == "fit", a, c, material, eq)
        result.update(shift=shift, segments=len(runs), segment=seg, offset=i, style=style, area=area)
        if area:
            result["jcorr"] = result["icorr"] / area
        zero = np.flatnonzero(t.y == 0)
        if len(zero):
            result["flags"].append("图中跳过零电流点")
        visible = np.flatnonzero(t.y != 0)
        result["breaks"] = np.flatnonzero(np.diff(visible) > 1).tolist()
        rows.append((name, t.x[visible] + shift, t.log[visible], None))
        rows.corrosion.append(result)
        notes.append(f"{name} · Eeq {result['eq'] + shift:.6g} V · Icorr {result['icorr']:.6g} A")
        if result["flags"]:
            notes.append("需复核 · " + "、".join(result["flags"]))
    return (
        (
            ("Potential (V vs. RHE)" if o.get("shift") not in (None, "") else "Potential (V, raw ref)"),
            "log₁₀(|I| / A)",
        ),
        rows,
        notes,
    )


def plot(ax, trace, color, x, y, single_trace, label):
    shift = trace["shift"]
    for k, part in enumerate(np.split(np.arange(len(x)), np.asarray(trace["breaks"], int) + 1)):
        ax.plot(x[part], y[part], color=color, linewidth=1.9, label=label if k == 0 else None)
    eq = trace["eq"] + shift
    if single_trace:
        ax.axvline(eq, color="#798591", ls=":", linewidth=1.2, zorder=0)
    for key, c in [("a", "#b64326"), ("c", "#21679e")]:
        v = trace[key]
        if v:
            a, b = v["actual"]
            lo = min(a, b, trace["eq"])
            hi = max(a, b, trace["eq"])
            shade = c if single_trace else color
            if single_trace:
                ax.axvspan(a + shift, b + shift, color=shade, alpha=0.07, lw=0)
            ends = np.array([lo, hi])
            ax.plot(ends + shift, v["m"] * ends + v["b"], color=shade, ls="--", lw=1.6)
            ax.plot(
                np.array([a, b]) + shift,
                v["m"] * np.array([a, b]) + v["b"],
                color=shade,
                ls="none",
                marker="o",
                markersize=5,
                zorder=5,
                markeredgecolor="white",
            )


def spreadsheet(wb, rows):
    from voltlab.reporting.datagrid import literal

    ws = wb.create_sheet("腐蚀分析")
    ws.freeze_panes = "B2"
    ws.column_dimensions["A"].width = 33
    ws.column_dimensions["B"].width = 42
    ws.column_dimensions["C"].width = 42
    ws.append(["文件", "结果与单位", "数值"])
    for (name, *_), d in zip(rows, rows.corrosion):

        def add(key, value):
            ws.append([literal(name), key, value])

        add("计算方式", d["style"])
        add("扫描段", d["segment"])
        add("Eeq · 原始标度 / V", d["eq"])
        add("Eeq · 图上标度 / V", d["eq"] + d["shift"])
        add("电位换算 / V", d["shift"])
        for key, unit in [
            ("rp", "Rp / Ω"),
            ("icorr", "Icorr / A"),
            ("jcorr", "jcorr / A cm⁻²"),
            ("mm", "mm / y"),
            ("mil", "mil / y"),
            ("ang", "Å / min"),
            ("gram", "g / h"),
            ("cross", "双支交点 · 原始标度 / V"),
            ("intersect", "双支交点 / A"),
        ]:
            if key in d:
                add(unit, d[key])
        for key, label in [("a", "阳极"), ("c", "阴极"), ("linear", "极化电阻")]:
            q = d.get(key)
            if not q:
                continue
            add(label + " · 段内起点 / 1 起算", q["i"] + 1)
            add(label + " · 段内终点 / 1 起算", q["j"] + 1)
            add(label + " · 点数", q["n"])
            add(label + " · R²", q["r2"])
            add(label + " · 回归斜率" + (" / A V⁻¹" if key == "linear" else " / dec V⁻¹"), q["m"])
            add(label + " · 原始标度截距", q["b"])
            if key != "linear":
                add(label + " · β / mV dec⁻¹", q["beta"] * 1000)
                add(label + " · Eeq 处外推 log₁₀(|I|/A)", q["intercept"])
                add(label + " · 图上实际最小电位 / V", min(q["actual"]) + d["shift"])
                add(label + " · 图上实际最大电位 / V", max(q["actual"]) + d["shift"])
        if d["flags"]:
            add("需复核", "、".join(d["flags"]))
