"""Non-destructive, serializable operations on the recorded signals."""

import numpy as np

from voltlab.analysis import baselines, signals
from voltlab.analysis.core import extrema_text, number, process
from voltlab.analysis.measure import branches
from voltlab.analysis.points import keep_slice
from voltlab.data import TraceName, phases
from voltlab.data.units import scale_current

NAMES = {
    "smooth": "最小二乘平滑",
    "lowpass": "傅里叶低通",
    "baseline": "多项式基线",
    "line": "两点扣基线",
    "drawLine": "画线校正",
    "snip": "去除首尾点",
    "replace": "修改单点",
    "subtract": "扣除背景",
    "mean": "信号平均",
    "multiply": "纵轴倍率",
    "offset": "纵轴平移",
    "interpolate": "傅里叶插值",
    "segment": "提取扫描段",
    "median": "中值去尖峰",
    "resample": "等间距重采样",
    "reverse": "电流反号",
}


def integer(settings, key, default, lo, hi):
    v = number(settings, key, default)
    if not v.is_integer() or not lo <= v <= hi:
        raise ValueError(f"需要 {lo} 至 {hi} 的整数")
    return int(v)


def required(p, key):
    if p.get(key) is None or not str(p.get(key)).strip():
        raise ValueError("请填写参数")
    return number(p, key)


def ranges(text):
    if not str(text or "").strip():
        raise ValueError("请填写要排除的峰区")
    out = []
    for item in str(text).replace("，", ",").replace("：", ":").split(","):
        try:
            a, b = map(float, item.split(":"))
        except (ValueError, TypeError):
            raise ValueError("峰区请按 起点:终点 填写，多区用逗号分开") from None
        if not np.isfinite([a, b]).all() or a == b:
            raise ValueError("峰区需要两个不同的有效端点")
        out.append(sorted((a, b)))
    return out


def axis_step(x):
    if len(x) < 2:
        raise ValueError("当前段至少需要两个点")
    dx = (x[-1] - x[0]) / (len(x) - 1)
    if dx == 0 or not np.allclose(np.diff(x), dx, rtol=2e-4, atol=1e-10):
        raise ValueError("需要等间隔且单向的横坐标，可先重采样")
    return dx


def slices(name, k, x):
    if k != "E":
        return phases.sections(name, x)
    pieces = branches(x)
    # The vertex belongs to the next segment in CHI uniform scan records.
    return [slice(s.start, s.stop - int(i < len(pieces) - 1)) for i, s in enumerate(pieces)]


def _staircase_settings(name):
    info = getattr(name, "metadata", None) or {}
    return number(info, "阶梯周期 / s"), number(info, "扫描步长 / mV")


def spacing_seconds(name, k, x, o):
    if k in ("t", "V", "U", "C", "Q", "ZT"):
        return abs(axis_step(x))
    if k == "E":
        if getattr(name, "technique", None) == "SCV":
            # 21.02 0x456ED5 uses step duration, not the ADC integration
            # window. Interpolation changes the step, not the sweep duration.
            period, step = _staircase_settings(name)
            if period <= 0 or step <= 0:
                raise ValueError("SCV 需要记录的阶梯周期和步长，频谱也可选择序号或原始横坐标倒数")
            return period * abs(axis_step(x)) * 1000 / step
        rate = number(o, "scan") or getattr(name, "scan", 0)
        if rate and rate > 0 and getattr(name, "technique", None) in ("CV", "LSV", "TAFEL", None):
            return abs(axis_step(x)) * 1000 / rate
    raise ValueError("需要真实时间间隔，线性扫描请填写扫速")


def _chi_grid(main, other):
    """21.02 compares each X with ±2 first steps, without interpolation."""
    if len(main) < 2 or len(main) != len(other):
        raise ValueError("原厂按序号匹配需要相同点数且至少两点")
    if not np.array_equal(np.sign(np.diff(main)), np.sign(np.diff(other))):
        raise ValueError("扫描方向、分段或停留位置不同，不能按序号合并")
    a, b = signals.rounded(main), signals.rounded(other)
    tolerance = 2 * abs(float(np.float32(a[1] - a[0])))
    if not np.isfinite(tolerance) or not np.all(np.abs(a - b) <= tolerance):
        raise ValueError("横轴差超出主曲线首个步长的两倍，不能按序号合并")


def combine(items, step):
    if len(items) < 2:
        raise ValueError("至少选择两条曲线")
    if len({d[0] for n, d in items}) != 1:
        raise ValueError("数据类型不同")
    if len({getattr(n, "technique", None) for n, d in items}) > 1:
        raise ValueError("方法不同，请选择相同实验方法")
    if len({getattr(n, "scan", None) for n, d in items}) > 1:
        raise ValueError("扫速不同，不能直接扣背景或平均")
    n0, (k, x, y, f) = items[0]
    grid = step.get("grid", "exact")
    if grid not in ("exact", "chi"):
        raise ValueError("请选择横轴匹配方式")
    chi = grid == "chi"
    if chi and k not in ("E", "t"):
        raise ValueError("原厂按序号匹配仅适用于电位或时间对应的电流曲线")
    staircase = None
    if chi and getattr(n0, "technique", None) == "SCV":
        staircase = _staircase_settings(n0)
        if any(_staircase_settings(n) != staircase for n, _ in items[1:]):
            raise ValueError("阶梯周期或步长不同，不能按序号合并")
    for n, (kind, xx, yy, ff) in items[1:]:
        if not np.array_equal(phases.breaks(n0, x), phases.breaks(n, xx)):
            raise ValueError("两条曲线的采样中断位置不同，不能直接扣背景或平均")
        if chi:
            if step["op"] == "mean":
                _chi_grid(x, xx)
            continue
        coord1, coord2 = (f, ff) if k == "Z" else (x, xx)
        if len(coord1) != len(coord2) or not np.allclose(coord1, coord2, rtol=1e-8, atol=1e-10):
            raise ValueError("横轴网格或扫描分段不一致，未进行扣除或平均")

    def named(title, coord_source=n0):
        v = TraceName(title + " · 原厂按序号" if chi else title)
        v.technique = getattr(n0, "technique", None)
        v.scan = getattr(n0, "scan", None)
        v.gap_times = phases.gap_times(coord_source)
        if staircase is not None:
            v.metadata = {"阶梯周期 / s": staircase[0], "扫描步长 / mV": staircase[1]}
        return v

    if step["op"] == "mean":
        if chi:
            # Binary32 addition in selection order, then a single division.
            avg = np.array(y, dtype=np.float32, copy=True)
            for _, (_, _, yy, _) in items[1:]:
                avg += np.asarray(yy, dtype=np.float32)
            avg = signals.rounded(avg / len(items))
        else:
            if k == "Z":
                x = np.mean([d[1] for _, d in items], axis=0)
            avg = np.mean([d[2] for _, d in items], axis=0)
        return [(named(f"平均 · {len(items)} 条"), (k, x, avg, f))]
    idx = integer(step, "blank", len(items), 1, len(items)) - 1
    base, (_, bx, by, _) = items[idx]
    if chi:
        rows = []
        blank = signals.rounded(by)
        for i, (n, (_, xx, yy, _)) in enumerate(items):
            if i == idx:
                continue
            _chi_grid(xx, bx)
            delta = signals.rounded(signals.rounded(yy) - blank)
            rows.append((named(f"{n} − {base}", base), (k, bx, delta, None)))
        return rows
    return [
        (named(f"{n} − {base}"), (k, xx - bx if k == "Z" else xx, yy - by, ff))
        for i, (n, (_, xx, yy, ff)) in enumerate(items)
        if i != idx
    ]


def compute_baseline(x, y, k, p, o):
    """For new steps, fix coordinates to the acquisition scale at definition time."""
    shift = number(o, "shift") if k in ("E", "ZE") else 0.0
    offset = number(p, "xShift", shift)
    if p["op"] == "baseline":
        windows = ranges(p.get("ignore", ""))
        method = p.get("algorithm", "stable")
        degree = integer(p, "degree", 1, 0, 8)
        # Older records used display coordinates and inclusive endpoints.
        if "xShift" not in p and method == "stable":
            return baselines.polynomial(x + offset, y, windows, degree, method)
        windows = [(a - offset, b - offset) for a, b in windows]
        result = baselines.polynomial(x, y, windows, degree, method)
        baselines.require_stable(result, x, y, degree, method)
        return result
    a, b = required(p, "left") - offset, required(p, "right") - offset
    if p["op"] == "drawLine":
        return baselines.drawn(
            x, y, [a, required(p, "startY"), b, required(p, "endY")], p.get("scope", "local")
        )
    if a == b or min(a, b) < min(x) - 1e-9 or max(a, b) > max(x) + 1e-9:
        raise ValueError("两个基线锚点都要在当前扫描段内")
    sign = 1 if x[0] < x[-1] else -1
    ya, yb = np.interp(sign * np.array([a, b]), sign * x, y)
    base = ya + (x - a) * (yb - ya) / (b - a)
    return baselines.Fit(base, y - base, np.ones(len(x), bool))


def signal_step(name, data, p, o):
    k, x, y, f = data
    op = p["op"]
    if op == "snip":
        a = integer(p, "start", 0, 0, 10**8)
        b = integer(p, "end", 0, 0, 10**8)
        s = keep_slice(len(x), a, b, compatible=p.get("rule") == "chi")
        return k, x[s], y[s], None if f is None else f[s]
    if k == "Z":
        raise ValueError("该操作不适用于复阻抗，请使用原始频率和实虚部")
    if op == "replace":
        i = integer(p, "index", 1, 1, len(x)) - 1
        if "before" in p:
            if (
                p.get("kind") != k
                or x[i] != required(p, "x")
                or y[i] != required(p, "before")
                or (p.get("trace") and p["trace"] != str(name))
            ):
                raise ValueError("所选点与修改前的信号不一致，不能套用这次修改")
        new = y.copy().astype(float)
        new[i] = required(p, "value")
        return k, x, new, f
    if op in ("offset", "multiply", "reverse"):
        v = -1 if op == "reverse" else required(p, "value")
        return k, x, y + v if op == "offset" else y * v, f
    parts = slices(name, k, x)
    if op == "segment":
        if k != "E":
            raise ValueError("只有电位扫描可以提取扫描段")
        idx = integer(p, "index", 1, 1, len(parts)) - 1
        s = parts[idx]
        if s.stop - s.start < 2:
            raise ValueError("该段尚未收到足够的数据")
        return k, x[s], y[s], None
    out_x = []
    out_y = []
    total = 0
    selected = integer(p, "segment", 0, 0, len(parts)) if op in ("line", "baseline", "drawLine") else 0
    for segment, s in enumerate(parts, 1):
        xx, yy = x[s], y[s]
        if selected and segment != selected:
            out_x.append(xx)
            out_y.append(yy)
            total += len(xx)
            continue
        if len(xx) < 2:
            raise ValueError("最后一段尚未收到足够的数据")
        if op == "smooth":
            win = integer(p, "points", 9, 5, 49)
            axis_step(xx)
            yy = signals.local(yy, win)
        elif op == "median":
            from scipy.ndimage import median_filter

            win = integer(p, "points", 5, 3, 49)
            if win % 2 != 1 or win > len(yy):
                raise ValueError("请用不超过当前段长度的奇数点")
            yy = median_filter(yy, size=win, mode="nearest")
        elif op == "lowpass":
            yy = signals.lowpass(yy, spacing_seconds(name, k, xx, o), required(p, "cutoff"))
        elif op == "interpolate":
            axis_step(xx)
            scale = integer(p, "scale", 2, 2, 64)
            yy = signals.interpolate(yy, scale)
            xx = np.linspace(xx[0], xx[-1], len(yy))
        elif op == "resample":
            count = integer(p, "count", len(xx), 2, 1000000)
            sign = 1 if xx[-1] > xx[0] else -1
            if np.any(sign * np.diff(xx) <= 0):
                raise ValueError("重采样需要单向无重复横坐标")
            grid = np.linspace(xx[0], xx[-1], count)
            yy = np.interp(sign * grid, sign * xx, yy)
            xx = grid
        elif op in ("line", "baseline", "drawLine"):
            result = compute_baseline(xx, yy, k, p, o)
            output = p.get("output", "difference")
            if output not in ("difference", "baseline"):
                raise ValueError("请选择扣除结果或基线")
            if output == "baseline" and selected and len(parts) > 1:
                raise ValueError("仅保留基线时，请先提取所需的扫描段或选择全部段")
            yy = result.difference if output == "difference" else result.values
        else:
            raise ValueError("未识别的处理方式")
        out_x.append(xx)
        out_y.append(yy)
        total += len(xx)
        if total > 2000000:
            raise ValueError("处理结果超过两百万点，请减小倍率")
    return k, np.concatenate(out_x), np.concatenate(out_y), None


def derive(items, o):
    steps = o.get("recipe", [])
    if not isinstance(steps, list) or len(steps) > 32:
        raise ValueError("处理步骤限 32 项")
    current = items
    for i, p in enumerate(steps, 1):
        if not isinstance(p, dict) or p.get("op") not in NAMES:
            raise ValueError(f"第 {i} 步格式错误")
        op = p["op"]
        try:
            if op in ("subtract", "mean"):
                current = combine(current, p)
            else:
                if op == "replace" and len(current) != 1:
                    raise ValueError("修改单点时仅选择一条曲线")
                current = [(name, signal_step(name, d, p, o)) for name, d in current]
            if any(
                len(x) < 2 or not np.isfinite(x).all() or not np.isfinite(y).all()
                for _, (_, x, y, _) in current
            ):
                raise ValueError("此操作导致无效结果")
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError(f"第 {i} 步 · {NAMES[op]} · {exc}") from None
    return current


def math_operation(a, p, label):
    op = p.get("mathOp", "multiply")
    if "mathValue" not in p:
        p = dict(p, mathValue=1)
    v = required(p, "mathValue") if op in ("multiply", "divide", "add", "subtract") else 1.0
    if op == "divide" and not v:
        raise ValueError("除数不能为零")
    unary = {
        "square": (np.square, "({})²"),
        "sqrt": (np.sqrt, "√({})"),
        "reciprocal": (np.reciprocal, "1 / ({})"),
        "log10": (np.log10, "log₁₀({})"),
        "ln": (np.log, "ln({})"),
        "exp": (np.exp, "exp({})"),
        "abs": (np.abs, "|{}|"),
    }
    ops = {"multiply": np.multiply, "divide": np.divide, "add": np.add, "subtract": np.subtract}
    with np.errstate(all="ignore"):
        if op in ops:
            result = ops[op](a, v)
        elif op in unary:
            f, fmt = unary[op]
            result = f(a.astype(float))
            label = fmt.format(label)
        else:
            raise ValueError("无效数学运算")
    if not np.isfinite(result).all():
        raise ValueError("数学运算超出定义域，请核对零点、正负值和范围")
    return result, label


def _legacy_unary(a, op, label):
    """Opt-in 0x456A40 conventions. Strict domain checking remains the default."""
    v = np.asarray(a, dtype=np.float32).astype(float)
    if not np.isfinite(v).all():
        raise ValueError("原厂单精度数学变换超出范围")
    note = ""
    if op == "sqrt":
        out = np.sqrt(np.abs(v))
        title = f"√|{label}|"
    elif op == "log10":
        nz = v != 0
        out = np.full_like(v, -20.0)
        out[nz] = np.log10(np.abs(v[nz]))
        title = f"log₁₀|{label}|"
        if not nz.all():
            note = f"{np.count_nonzero(~nz)} 个零值按原厂记作 −20"
    elif op == "reciprocal":
        nz = v != 0
        out = np.full_like(v, 1e20)
        out[nz] = 1 / v[nz]
        title = f"1 / ({label})"
        if not nz.all():
            note = f"{np.count_nonzero(~nz)} 个零值按原厂记作 10²⁰，不是有效倒数"
    elif op == "exp":
        out = np.exp(np.clip(v, -50.0, 50.0))
        title = f"exp({label})"
        if n := np.count_nonzero(np.abs(v) > 50):
            note = f"{n} 个指数按原厂限制到 ±50"
    elif op == "square":
        # The reference only caps large *positive* operands before squaring.
        out = np.minimum(v, 1e10) ** 2
        title = f"({label})²"
        if n := np.count_nonzero(v > 1e10):
            note = f"{n} 个大于 10¹⁰ 的正值平方按原厂记作 10²⁰"
    else:
        raise ValueError("无效原厂数学运算")
    if np.max(abs(out)) > np.finfo(np.float32).max:
        raise ValueError("原厂单精度数学变换超出范围")
    return out.astype(np.float32).astype(float), title, note


def _units(label):
    return label[label.rfind("(") + 1 : -1] if label.endswith(")") else label


def transform(items, o):
    k = items[0][1][0]
    if k == "Z":
        raise ValueError("复阻抗请使用专用频谱或电路分析")
    mode = o.get("transform", "derivative")
    # Scale only for presentation. A-s integration and V derivatives have explicit units.
    base = dict(o, mode="raw", r="", cycle="", scan="")
    profile = o.get("spectrumView", "positive") if mode == "fft" else "positive"
    if profile not in ("positive", "full", "log"):
        raise ValueError("请选择单边、全谱或对数全谱")
    math_op = o.get("mathOp", "")
    legacy = mode == "math" and math_op in ("chiExp", "chiLog10", "chiSquare", "chiSqrt", "chiReciprocal")
    if profile != "positive" or legacy:
        # CHI reads the data columns, not the axis labelling multiplier.
        # Scaling before log changes its values, unlike a linear presentation.
        labels, rows, _ = process(items, dict(base, area="", shift=""))
    else:
        labels, rows, _ = scale_current(process(items, base), o.setdefault("paper", {}))
    out = []
    notes = []
    xlabel, ylabel = labels
    yunit = _units(ylabel)
    xu = "V" if k in ("E", "ZE") else "point" if k == "index" else "s"
    for index, (name, x, y, _) in enumerate(rows, 1):
        if mode == "math":
            dim = o.get("mathAxis", "y")
            if dim not in ("x", "y"):
                raise ValueError("请选择 X 或 Y 列，未替换成其他通道")
            axis = 0 if dim == "x" else 1
            labels2 = list(labels)
            a = [x, y]
            warning = ""
            if legacy:
                a[axis], labels2[axis], warning = _legacy_unary(
                    a[axis], math_op[3:].lower(), labels[axis]
                )
            else:
                a[axis], labels2[axis] = math_operation(a[axis], o, labels[axis])
            cuts = phases.breaks(name, x)
            if len(cuts) and axis == 0:
                name = TraceName(str(name))
                name.gap_indices = cuts
            out.append((name, a[0], a[1], None))
            note = f"{index:02}  {name}  ·  对 {dim.upper()} 列运算 · {len(a[0])} 点"
            if legacy:
                note += " · 原厂输入列单位，未经参比、面积和显示倍率换算"
                if warning:
                    note += " · " + warning
            notes.append(note)
            continue
        pieces = slices(name, k, x)
        for j, s in enumerate(pieces):
            a, b = x[s], y[s]
            if len(a) < 2:
                raise ValueError("扫描段不足两个点，请等待更多数据")
            title = str(name) + (f" · {j + 1} 段" if len(pieces) > 1 else "")
            orientation = o.get("orientation", "path")
            increasing = orientation == "path"
            if orientation not in ("path", "signed"):
                raise ValueError("请指定步长方向")
            labels2 = [xlabel, ylabel]
            details = ""
            if mode == "derivative":
                order = integer(o, "derivOrder", 1, 1, 5)
                width = integer(o, "derivWidth", 9, 5, 49)
                step = axis_step(a)
                b = signals.local(b, width, order, abs(step) if increasing else step)
                exp = ["", "", "²", "³", "⁴", "⁵"][order]
                labels2[1] = f"D{exp} ({yunit} / {xu}{exp})"
            elif mode == "integral":
                h = axis_step(a)
                b = signals.integral(b, abs(h) if increasing else h)
                if k == "t":
                    unit = {
                        "A": "C",
                        "mA": "mC",
                        "µA": "µC",
                        "nA": "nC",
                        "pA": "pC",
                        "mA cm⁻²": "mC cm⁻²",
                    }[yunit]
                    labels2[1] = ("Charge density" if "cm" in unit else "Charge") + f" ({unit})"
                else:
                    labels2[1] = f"Integral ({yunit} {xu})"
            elif mode in ("semiintegral", "semiderivative"):
                der = mode == "semiderivative"
                b = signals.semi(b, abs(axis_step(a)), der)
                labels2[1] = (
                    ("Half derivative" if der else "Half integral")
                    + f" ({yunit} "
                    + ("/ " if der else "")
                    + f"√{xu})"
                )
            elif mode == "fft":
                axis = o.get("spectrumAxis", "frequency")
                component = o.get("component", "abs")
                samples = len(a)
                size = signals.fft_size(samples)
                full = profile != "positive"
                b = (
                    signals.native_spectrum(b, component, logarithmic=profile == "log")
                    if full
                    else signals.spectrum(b, component)
                )
                bins = np.arange(len(b), dtype=float)
                if axis == "index":
                    a = bins
                    labels2[0] = "Component"
                elif axis == "frequency":
                    dt = spacing_seconds(name, k, a, o)
                    a = bins / (size * dt) if full else np.fft.rfftfreq(size, d=dt)
                    labels2[0] = "Frequency / Hz"
                elif axis == "native":
                    dx = abs(axis_step(a))
                    a = bins / (size * dx) if full else np.fft.rfftfreq(size, d=dx)
                    labels2[0] = "Frequency / " + ("Hz" if xu == "s" else xu + "⁻¹")
                else:
                    raise ValueError("未识别频谱横坐标")
                quantity = {"abs": "|FFT|", "real": "Re(FFT)", "imag": "Im(FFT)"}[component]
                labels2[1] = (
                    f"log₁₀ [{quantity} / {yunit}]" if profile == "log" else quantity + f" ({yunit})"
                )
                if full:
                    details = f" · 按输入列原始单位 {yunit} 计算全谱。"
                    if size != samples:
                        details += f"补零至 {size} 点。"
                    if size > 2:
                        details += f"第 {size // 2 + 2} 点起为负频率，横轴按原厂顺序回绕。"
                    if profile == "log":
                        details += (
                            "小于 10⁻³⁸ 的分量（含负值）记作 −38，非 dB。近零分量可能受舍入误差影响。"
                        )
                if axis == "frequency" and getattr(name, "technique", None) == "SCV":
                    details += " · 按记录的设定阶梯周期换算，未使用采样窗宽。"
            else:
                raise ValueError("未选择数据变换")
            if not np.isfinite(b).all():
                raise ValueError("信号范围过大，请更换单位或参数")
            out.append((title, a, b, None))
            low, high = extrema_text(min(b), max(b), 6)
            suffix = "" if mode == "fft" and profile == "log" else " " + _units(labels2[1])
            notes.append(
                f"{index:02}  {title}  ·  {len(a)} 点 · 最小 {low} / 最大 {high}{suffix}"
                + details
                + (f" · 末值 {b[-1]:.6g}" if mode in ("integral", "semiintegral") else "")
            )
    return tuple(labels2), out, notes
