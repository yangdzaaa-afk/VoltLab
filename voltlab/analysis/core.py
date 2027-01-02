import numpy as np
from scipy.optimize import least_squares
from scipy.stats import linregress

from voltlab.analysis.convention import positive
from voltlab.analysis.sections import cv_cycle
from voltlab.data import phases
from voltlab.data.units import extrema_text, impedance_axis


class TafelRows(list):
    """Selected measured points and one independent regression per source."""

    def __init__(self):
        super().__init__()
        self.tafel = []
        self.fit_inputs = []
        self.potential_label = ""


class ImpedanceFitRows(list):
    """Each calculated trace immediately precedes its measured spectrum."""

    def fitted_label(self, index):
        return "" if index % 2 else f"Fit {index // 2 + 1}"


class CapacitanceRows(list):
    """Carry the actual branch interpolation and absolute fit alongside the chart."""

    def __init__(self, points, branches, fit, target, area, cs):
        super().__init__([points])
        self.crossings = np.asarray(branches)
        self.display_fit = (fit.slope / (area or 1), 1000 * fit.intercept / (area or 1), fit.rvalue**2)
        self.target = target
        self.capacitance = dict(Cdl_F=fit.slope, intercept_A=fit.intercept, r2=fit.rvalue**2)
        if area:
            self.capacitance.update(area_cm2=area, Cdl_F_cm2=fit.slope / area)
        if cs:
            self.capacitance.update(Cs_uF_cm2=cs, ECSA_cm2=fit.slope * 1e6 / cs)


def small_value(q, symbol):
    if q == 0:
        return "0 " + symbol
    scale, unit = next(
        (f, u)
        for f, u in [(1, ""), (1e3, "m"), (1e6, "µ"), (1e9, "n"), (1e12, "p")]
        if abs(q) * f >= 1 or f == 1e12
    )
    return f"{q * scale:.5g} {unit}{symbol}"


def charge_text(q):
    return small_value(q, "C")


def entered_rate(options):
    value = options.get("scan")
    return value is not None and bool(str(value).strip())


def integration_rate(name, options):
    rate = number(options, "scan", getattr(name, "scan", None) or 0)
    if rate < 0 or (entered_rate(options) and rate == 0):
        raise ValueError("积分扫速必须为正")
    return rate or None


def number(options, key, default=0):
    value = options.get(key)
    if value is None or (isinstance(value, str) and not value.strip()):
        value = default
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("请填写有效数字") from None
    if not np.isfinite(value):
        raise ValueError("参数需为有限数值")
    return value


def process(items, o, *, trace_conditions=None):
    if len({d[0] for _, d in items}) != 1:
        raise ValueError("请选择同类数据叠加")
    k = items[0][1][0]
    r = number(o, "r")
    if trace_conditions:
        area, shift = trace_conditions["values"][0]
        rhe = trace_conditions["rhe"]
    else:
        area, shift = [number(o, key) for key in ("area", "shift")]
        rhe = bool(o.get("shift"))
    if area < 0 or r < 0 or (o.get("area") and not area):
        raise ValueError("面积需为正，电阻不能为负")
    if k != "E" and (r or (k not in ("V", "ZE") and o.get("shift")) or o.get("cycle")):
        raise ValueError("请清空电位修正和圈号")
    labels = {
        "E": ("Potential (V vs. RHE)" if rhe else "Potential (V, raw ref)", "Current (A)"),
        "index": ("Point", "Current (A)"),
        "ZE": ("Potential (V vs. RHE)" if rhe else "Potential (V, raw ref)", "Z (Ω)"),
        "ZT": ("Time (s)", "Z (Ω)"),
        "U": ("Time (s)", "Voltage (V)"),
        "V": ("Time (s)", "Potential (V vs. RHE)" if rhe else "Potential (V, raw ref)"),
        "C": ("Time (s)", "Charge (C)"),
        "t": ("Time (s)", "Current (A)"),
        "Q": ("Time (s)", "Δf (Hz)"),
        "Z": ("Z′ (Ω)", "−Z″ (Ω)"),
    }[k]
    if area and k in ("E", "t"):
        labels = labels[0], "Current density (mA cm⁻²)"
    if k in ("ZE", "ZT"):
        labels = labels[0], impedance_axis(n for n, _ in items)
    out, notes, caps, branches = [], [], [], []
    mode = o.get("mode", "raw")
    if mode == "eis":
        out = ImpedanceFitRows()
    if mode == "tafel":
        out = TafelRows()
        out.potential_label = ("iR corrected " if r else "") + labels[0]
    methods = {n.technique for n, _ in items if getattr(n, "technique", None)}
    if (mode == "cap" or o.get("cycle")) and methods - {"CV"}:
        raise ValueError("圈号和双电层电容只适用于循环伏安数据")
    if mode == "tafel" and methods - {"TAFEL", "LSV", "CV"}:
        raise ValueError("请选择单向极化扫描数据")
    rates = []
    if mode == "cap":
        rates = (
            [float(v) for v in o["rates"].replace("，", ",").split(",")]
            if o.get("rates", "").strip()
            else [getattr(n, "scan", None) or 0 for n, _ in items]
        )
    if mode == "cap" and (
        k != "E"
        or len(rates) != len(items)
        or len(set(rates)) < 3
        or not all(np.isfinite(rates))
        or min(rates) <= 0
        or r
    ):
        raise ValueError("请按文件顺序填入正扫速，至少三种，清空 iR 修正")
    for idx, (name, (kind, x, y, f)) in enumerate(items):
        if trace_conditions:
            area, shift = trace_conditions["values"][idx]
        prefix = f"{idx + 1:02}  {name}  ·  "
        if k == "ZE":
            x = x + shift
        if k == "V":
            y = y + shift
        if k == "E":
            if o.get("cycle") not in (None, ""):
                sl, _ = cv_cycle(name, x, o["cycle"])
                x, y = x[sl], y[sl]
                if f is not None:
                    f = f[sl]
            correction = (1.0 if positive(name, o)[0] == "cathodic" else -1.0) if r else 0.0
            x = x + shift + correction * y * r
        if mode == "cap":
            if not str(o.get("target", "")).strip():
                raise ValueError("请填写取双电层电流的目标电位")
            target = number(o, "target")
            hits = np.flatnonzero((x[:-1] > target) != (x[1:] > target))
            if len(hits) != 2 or min(x) >= target or max(x) <= target:
                raise ValueError(prefix + "请选单圈，确保目标电位有两次交点")
            current = y[hits] + (target - x[hits]) * np.diff(y)[hits] / np.diff(x)[hits]
            # Keep increasing/decreasing branches in a fixed order regardless of scan direction.
            branches.append(current if x[hits[0] + 1] > x[hits[0]] else current[::-1])
            caps.append(abs(current[1] - current[0]) / 2)
        if area and k in ("E", "t"):
            y = y * 1000 / area
        if mode == "tafel":
            if k != "E" or not area:
                raise ValueError("Tafel 需要电位曲线和电极面积")
            if any(not str(o.get(key, "")).strip() for key in ("low", "high", "eq")):
                raise ValueError("请填写拟合区间和与图同标度的平衡电位")
            low, high, eq = (number(o, key) for key in ("low", "high", "eq"))
            if low >= high:
                raise ValueError("拟合上限必须高于下限")
            mask = (x >= low) & (x <= high) & (y != 0)
            if np.any(np.diff(np.flatnonzero(mask)) != 1):
                raise ValueError("拟合区间包含多段或过零点，请缩小范围或分段")
            a, b = x[mask], y[mask]
            if len(a) < 3 or np.ptp(np.sign(b)) or (np.diff(a).min() < 0 < np.diff(a).max()):
                raise ValueError("请选择单向、同号的拟合段，至少 3 点")
            out.fit_inputs.append((a, b))
            x, y = np.log10(abs(b)), 1000 * (a - eq)
            if not np.isfinite(x).all() or not np.isfinite(y).all() or np.ptp(x) == 0:
                raise ValueError("拟合区间内的电流密度需有可辨识的变化")
            if np.ptp(y) == 0:
                raise ValueError("拟合区间内的电位需有可辨识的变化")
            fit = linregress(x, y)
            if not np.isfinite([fit.slope, fit.intercept, fit.rvalue]).all():
                raise ValueError("Tafel 拟合结果无效，请检查区间和数据")
            out.tafel.append((float(fit.slope), float(fit.intercept), float(fit.rvalue**2)))
            notes.append(prefix + f"{fit.slope:.4g} mV/dec  ·  R² {fit.rvalue**2:.5f}")
            labels = ("log₁₀ |j / (mA cm⁻²)|", "η (mV)")
        elif mode in ("bode", "phase", "negative"):
            if k != "Z" or min(f) <= 0:
                raise ValueError("请选择含正频率的阻抗数据")
            z = x - 1j * y
            x = f
            y = np.abs(z) if mode == "bode" else np.angle(z, deg=True)
            labels = ("Frequency (Hz)", "|Z| (Ω)" if mode == "bode" else "Phase (°)")
            if mode == "negative":
                y = -y
                labels = ("Frequency (Hz)", "−Phase angle (°)")
            low, high = extrema_text(y.min(), y.max(), 4)
            notes.append(prefix + f"{len(x)} 点 · {low} 至 {high} {'Ω' if mode == 'bode' else '°'}")
            f = None
        elif mode == "eis":
            if k != "Z" or len(x) < 6 or min(f) <= 0 or np.ptp(x) <= 0:
                raise ValueError("请提供至少 6 点的有效阻抗谱")

            def model(p):
                rs, rct, cap = np.exp(p)
                return rs + rct / (1 + 2j * np.pi * f * rct * cap)

            def fun(p):
                d = model(p) - (x - 1j * y)
                return np.r_[d.real, d.imag]

            fit = least_squares(
                fun,
                np.log([max(min(x), 1e-6), np.ptp(x), 1 / (2 * np.pi * f[y.argmax()] * np.ptp(x))]),
                bounds=(-50, 50),
            )
            if not fit.success or np.linalg.matrix_rank(fit.jac) < 3:
                raise ValueError("拟合未收敛或参数不可辨识")
            rs, rt, cap = np.exp(fit.x)
            notes.append(
                prefix
                + f"Rs {rs:.4g} Ω · Rct {rt:.4g} Ω · C {cap * 1e6:.4g} μF · RMSE {np.mean(fit.fun**2) ** 0.5:.3g} Ω"
            )
            z = model(fit.x)
            out.append((name + " fit", z.real, -z.imag, f))
        else:
            unit = (
                "mA/cm²"
                if area and k in ("E", "t")
                else {
                    "E": "A",
                    "t": "A",
                    "Z": "Ω",
                    "Q": "Hz",
                    "C": "C",
                    "V": "V",
                    "U": "V",
                    "index": "A",
                    "ZE": "Ω",
                    "ZT": "Ω",
                }[k]
            )
            low, high = extrema_text(y.min(), y.max())
            msg = f"{len(x):,} 点 · 最小 {low} / 最大 {high} {unit}"
            source = getattr(name, "source", None) or {}
            meta = getattr(name, "metadata", None) or {}
            if "接收状态" in meta:
                msg += " · " + meta.get("来源", "") + " · " + meta.get("恢复提示", meta["接收状态"])
                flags = source.get("溢出标志")
                if flags is not None and not o.get("cycle") and not o.get("recipe"):
                    spikes = np.flatnonzero(flags[: len(x)])
                    if len(spikes):
                        msg += f" · 溢出 {len(spikes)} 点，首次在第 {spikes[0] + 1} 点"
                q = source.get("接收累积电量 / C")
                if q is not None and len(q) >= len(x) and not o.get("cycle") and not o.get("recipe"):
                    total = q[len(x) - 1]
                    if meta.get("断夹电流输入") is True:
                        msg += (
                            f" · 氧化为正电量 {charge_text(-total)} · 方向设置前电量 {charge_text(total)}"
                        )
                    else:
                        integral_q = source.get("按设定间隔积分电量 / C")
                        if k == "t" and integral_q is not None and len(integral_q) >= len(x):
                            msg += f" · 按设定间隔积分 {charge_text(integral_q[len(x) - 1])}"
                            usage = (
                                "截止用原厂累计"
                                if meta.get("累计电量截止 / C") is not None
                                else "原厂算法累计"
                            )
                            msg += f" · {usage} {charge_text(total)}"
                        else:
                            msg += f" · 接收累积电量 {charge_text(total)}"
            if (
                k == "t"
                and np.all(np.diff(x) > 0)
                and getattr(name, "technique", None) not in ("DPA", "DDPA", "TPA", "IPAD", "ECN", "SSF")
            ):
                printed = (getattr(name, "source", None) or {}).get("原表电量 / C")
                if printed is not None and len(printed) >= len(x) and not o.get("recipe"):
                    msg += f" · 原表电量 {charge_text(printed[len(x) - 1])}"
                paired = (
                    printed is not None or "接收累积电量 / C" in source or "阶跃序列 / V vs. Ref." in meta
                )
                label = "首末点间梯形积分" if paired and not o.get("recipe") else "积分"
                integral = phases.integrate(name, x, y)
                if phases.phased(name) and not o.get("recipe"):
                    label = "各保持段内积分之和" if name.technique == "CP" else "首末点间梯形积分"
                    native = source.get("原厂监测电量 / C")
                    if native is not None:
                        msg += f" · 原厂监测电量 {charge_text(native[len(x) - 1])}"
                if integral is not None:
                    result = f"{integral:.5g} mC/cm²" if area else charge_text(integral)
                    msg += f" · {label} {result}"
                else:
                    msg += " · 各段仅一个读数，未积分"
            if (getattr(name, "metadata", None) or {}).get("时间轴"):
                msg += " · " + name.metadata["时间轴"]
            if (
                k == "E"
                and getattr(name, "technique", None) in ("CV", "LSV", "TAFEL")
                and not o.get("cycle")
                and not o.get("recipe")
            ):
                # The axis may have been iR-corrected. Use raw potential steps.
                raw = items[idx][1][1]
                rate = integration_rate(name, o)
                if rate and len(raw) > 1 and (entered_rate(o) or "接收累积电量 / C" not in source):
                    delta = abs(np.diff(raw))
                    interval = meta.get("电位间隔 / V") or float(np.median(delta))
                    if interval and np.allclose(delta, interval, atol=2.0e-6, rtol=5.0e-4):
                        charge = np.sum(items[idx][1][2]) * interval * 1000 / rate
                        msg += f" · {rate:g} mV/s · 电量 {charge_text(charge)}"
                    else:
                        msg += " · 电位间隔不一，未按固定步长积分"
            if k == "E":
                scale, unit = (1000, "mV") if meta.get("内置电阻") is True and mode == "raw" else (1, "V")
                msg += f" · 对应电位 {scale * x[y.argmin()]:.5g} / {scale * x[y.argmax()]:.5g} {unit}"
            notes.append(prefix + msg)
        out.append((name, x, y, f))
    if mode == "cap":
        fit = linregress(np.array(rates) / 1000, caps)
        cs = number(o, "cs")
        if cs < 0 or fit.slope <= 0:
            raise ValueError("请核对扫速顺序、交点和比电容")
        notes.insert(
            0,
            "扫速 (mV/s) "
            + ", ".join(f"{v:g}" for v in rates)
            + "\n"
            + f"Cdl {fit.slope * 1000:.5g} mF · R² {fit.rvalue**2:.5f}"
            + (f" · Cdl/area {fit.slope * 1000 / area:.5g} mF/cm²" if area else "")
            + (f" · ECSA {fit.slope * 1e6 / cs:.5g} cm²" if cs else ""),
        )
        # The regression is on absolute current so Cs always yields total
        # ECSA (cm²). A confirmed geometric area only changes presentation
        # and adds the areal capacitance; it must not change that result.
        points = ("Δj/2" if area else "ΔI/2", np.array(rates), np.array(caps) * 1000 / (area or 1), None)
        out = CapacitanceRows(points, branches, fit, target, area, cs)
        out.potential_label = labels[0]
        labels = ("Scan rate (mV/s)", "Δj / 2 (mA cm⁻²)" if area else "ΔI / 2 (mA)")
    return labels, out, notes
