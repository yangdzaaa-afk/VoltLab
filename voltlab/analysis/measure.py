"""Manual two-anchor peaks and time-window statistics. Raw inputs are immutable."""

import numpy as np
from scipy.stats import linregress

from voltlab.analysis.convention import scan_direction
from voltlab.analysis.core import charge_text, number, process
from voltlab.data import phases
from voltlab.data.units import scale_current


class MeasuredRows(list):
    """Carry plot annotations and numeric workbook rows with this render only."""

    def __init__(self, rows):
        super().__init__(rows)
        self.metrics = []
        self.overlay = []
        self.fit = None
        self.warning = ""
        self.segments = 1


def branches(x):
    # A vertex is shared for drawing, but no integration interval is duplicated.
    delta = np.diff(x)
    valid = np.flatnonzero(delta)
    if not len(valid):
        raise ValueError("电位没有变化，无法分段")
    turns = valid[1:][np.sign(delta[valid][1:]) != np.sign(delta[valid][:-1])]
    edges = [0, *turns, len(x) - 1]
    return [slice(int(a), int(b) + 1) for a, b in zip(edges, edges[1:])]


def peak_sections(name, x):
    """Assign each CHI reversal to one leg without discarding either midpoint."""
    method = getattr(name, "technique", None)
    if method not in ("CV", "SCV", "TAFEL"):
        return branches(x)
    source = getattr(name, "source", None) or {}
    if "扫描段" in source and (getattr(name, "metadata", None) or {}).get("试读方案"):
        tags = np.asarray(source["扫描段"])
        if (
            tags.shape == np.shape(x)
            and len(tags)
            and tags[0] == 1
            and np.isin(np.diff(tags), [0, 1]).all()
        ):
            cuts = np.flatnonzero(np.diff(tags)) + 1
            edges = [0, *map(int, cuts), len(x)]
            return [slice(a, b) for a, b in zip(edges, edges[1:])]
    # At a shared vertex the next scan owns the reading. For interval
    # midpoints the short interval straddles the vertex instead.
    cuts = [s.start for s in branches(x)[1:]]
    if method == "CV" and cuts:
        delta = np.abs(np.diff(x))
        step = float(np.median(delta))
        for i, t in enumerate(cuts):
            if (
                t + 1 < len(delta)
                and delta[t] < 0.999 * step
                and min(delta[t - 1], delta[t + 1]) >= 0.999 * step
            ):
                cuts[i] += 1
    edges = [0, *cuts, len(x)]
    return [slice(a, b) for a, b in zip(edges, edges[1:])]


def clip(x, y, raw, lo, hi):
    # Work on one monotone branch. Interpolate endpoints only, never sort a loop.
    if x[0] > x[-1]:
        x, y, raw = x[::-1], y[::-1], raw[::-1]
    if np.any(np.diff(x) <= 0):
        raise ValueError("横轴有重复值或折返，请检查原始数据和 iR 设置")
    if lo < x[0] - 1e-12 or hi > x[-1] + 1e-12:
        raise ValueError("所选区间未被完整覆盖，请缩小范围或等待更多数据")
    v = np.r_[max(lo, x[0]), x[(x > lo + 1e-12) & (x < hi - 1e-12)], min(hi, x[-1])]
    return v, np.interp(v, x, y), np.interp(v, x, raw)


def interval(o):
    a, b = [str(o.get(key, "")).strip() for key in ("fromX", "toX")]
    if not a and not b:
        return None
    if not a or not b:
        raise ValueError("请填齐两端，或在图中拖选区间")
    lo, hi = number(o, "fromX"), number(o, "toX")
    if hi - lo <= 1e-12:
        raise ValueError("区间上限必须大于下限")
    return lo, hi


def unit_factor(unit, area):
    scaling = {"A": 1.0, "mA": 1e-3, "µA": 1e-6, "nA": 1e-9, "pA": 1e-12}[unit.split()[0]]
    return scaling * (area if area and "cm⁻²" in unit else 1.0)


def peak(x, y, raw, polarity):
    if len(x) < 3:
        raise ValueError("区间内需有峰和两侧基线点")
    base = np.interp(x, x[[0, -1]], y[[0, -1]])
    diff = y - base
    if polarity not in ("up", "down", "auto"):
        raise ValueError("峰方向无效")
    strength = abs(diff) if polarity == "auto" else diff if polarity == "up" else -diff
    j = int(np.argmax(strength))
    if strength[j] <= np.max(abs(y)) * 1e-12 or j in (0, len(x) - 1):
        raise ValueError("未找到该方向的内部峰，请调整方向或区间")
    # Signed area, always integrating in increasing physical potential.
    return j, base, diff, float(np.trapezoid(diff, raw))


def measure(items, o, preview=False):
    kind = items[0][1][0]
    if kind not in ("E", "t", "V", "U", "C", "Q", "ZT") or any(d[0] != kind for _, d in items):
        raise ValueError("请选择同类的电位扫描或时间序列")
    potential = kind == "E"
    area = number(o, "area")
    segment = float(number(o, "segment", 1)) if potential else 1.0
    if segment < 1 or not segment.is_integer():
        raise ValueError("扫描段号应为正整数")
    chosen = []
    counts = []
    for name, (_, x, y, f) in items:
        if not potential and np.any(np.diff(x) <= 0):
            raise ValueError("区间统计需要严格递增的时间轴")
        scopes = branches(x) if potential else [slice(None)]
        counts.append(len(scopes))
        if segment > len(scopes):
            raise ValueError(f"{name} 当前只有 {len(scopes)} 段")
        sl = scopes[int(segment) - 1]
        chosen.append((name, (kind, x[sl], y[sl], None if f is None else f[sl])))
    raw_o = dict(o, mode="raw", cycle="", scan="")
    labels, lines, _ = scale_current(process(chosen, raw_o), o.setdefault("paper", {}))
    rows = MeasuredRows(lines)
    rows.segments = min(counts)
    unit = labels[1].split("(")[-1].rstrip(")")
    if kind == "V":
        unit = "V"
    notes = []
    try:
        window = interval(o)
        if not window:
            raise ValueError("在曲线上横向拖选，或填写两端数值")
        lo, hi = window
        for i, ((name, x, y, _), (_, (_, raw, _, _))) in enumerate(zip(lines, chosen)):
            gaps = phases.breaks(name, x)
            if len(gaps) and np.any((lo < x[gaps] - 1e-12) & (hi > x[gaps - 1] + 1e-12)):
                raise ValueError("选区跨过未采样时段，请在同一连续段内选取")
            v, w, u = clip(x, y, raw, lo, hi)
            desc = f"{i + 1:02}  {name}  ·  "
            if potential:
                j, base, diff, integral = peak(v, w, u, o.get("polarity", "auto"))
                rate = getattr(name, "scan", None)
                direction = "升电位" if raw[-1] > raw[0] else "降电位"
                gain = unit_factor(unit, area)
                stats = {
                    "扫描段": int(segment),
                    "方向": direction,
                    "下限 / V": lo,
                    "上限 / V": hi,
                    "左端 / " + unit: w[0],
                    "右端 / " + unit: w[-1],
                    "Ep / V": v[j],
                    "峰处读数 / " + unit: w[j],
                    "基线 / " + unit: base[j],
                    "净峰高 / " + unit: diff[j],
                    "净峰电流 / A": diff[j] * gain,
                    "扫速 / (mV/s)": rate,
                    "有符号净电量 / C": None,
                }
                desc += f"{direction} · 峰电位 {v[j]:.6g} V · 净峰高 {diff[j]:.5g} {unit} · 基线 {base[j]:.5g} {unit}"
                # Only known constant-rate sweeps have a defined conversion to time.
                if rate and rate > 0 and getattr(name, "technique", None) in ("CV", "LSV", "TAFEL"):
                    q = integral * gain * 1000 / rate
                    stats["有符号净电量 / C"] = q
                    desc += " · 净电量 " + charge_text(q)
                rows.overlay.append((v, w, base, j))
            else:
                avg = np.trapezoid(w, v) / (hi - lo)
                stats = {
                    "开始 / s": lo,
                    "结束 / s": hi,
                    "时长 / s": hi - lo,
                    "起值 / " + unit: w[0],
                    "终值 / " + unit: w[-1],
                    "时间均值 / " + unit: avg,
                    "变化量 / " + unit: w[-1] - w[0],
                    "最小 / " + unit: min(w),
                    "最大 / " + unit: max(w),
                }
                desc += f"{hi - lo:.6g} s · 时间均值 {avg:.5g} {unit} · 变化量 {w[-1] - w[0]:.5g} {unit}"
                if kind == "t" and getattr(name, "technique", None) not in (
                    "DPA",
                    "DDPA",
                    "TPA",
                    "ECN",
                    "IPAD",
                ):
                    q = float(np.trapezoid(w, v) * unit_factor(unit, area))
                    stats["区间电量 / C"] = q
                    desc += " · 区间电量 " + charge_text(q)
                rows.overlay.append((v, w, None, None))
            rows.metrics.append((str(name), stats))
            notes.append(desc)
        relationship = o.get("relationship", "curve") if potential else "curve"
        if relationship != "curve":
            return regression(rows, relationship, unit, notes, labels[0])
    except ValueError as exc:
        if not preview:
            raise
        rows.metrics.clear()
        rows.overlay.clear()
        rows.warning = str(exc)
        notes = []
    return labels, rows, notes


def regression(rows, kind, unit, notes, potential_label):
    if kind not in ("rate", "sqrt", "log"):
        raise ValueError("请选择扫速关系")
    rates = [getattr(n, "scan", None) for n, *_ in rows]
    techs = {getattr(n, "technique", None) for n, *_ in rows}
    if len(techs) != 1 or not techs <= {"CV", "LSV"} or not all(rates) or len(set(rates)) < 3:
        raise ValueError("请选同方法且至少三种扫速的 CV 或 LSV BIN")
    if len({a["方向"] for _, a in rows.metrics}) != 1:
        raise ValueError("扫描方向不一致，不能合并拟合")
    heights = np.array([a["净峰高 / " + unit] for _, a in rows.metrics])
    if np.ptp(np.sign(heights)):
        raise ValueError("净峰方向不一致，请指定同一峰方向")
    x = np.asarray(rates, dtype=float)
    y = heights
    xlabel = "Scan rate (mV/s)"
    ylabel = "Peak height (" + unit + ")"
    if kind == "sqrt":
        x = np.sqrt(x)
        xlabel = "√[v / (mV/s)]"
    elif kind == "log":
        x = np.log10(x)
        y = np.array([a["Ep / V"] for _, a in rows.metrics])
        xlabel = "log₁₀ [v / (mV/s)]"
        # The selected peak coordinates are those of the actual plotted
        # potential axis. Do not label unconverted reference values as RHE.
        ylabel = potential_label.replace("Potential", "Peak potential", 1)
    fit = linregress(x, y)
    if not np.ptp(y) or not np.isfinite([fit.slope, fit.intercept, fit.rvalue]).all():
        raise ValueError("纵坐标无有效变化，无法报告拟合优度")
    result = MeasuredRows([("Peaks", x, y, None)])
    result.segments = rows.segments
    result.metrics = rows.metrics
    result.fit = (float(fit.slope), float(fit.intercept), float(fit.rvalue**2))
    for (_, stats), vx, vy in zip(result.metrics, x, y):
        stats.update(
            {
                "拟合 X": vx,
                "拟合 Y": vy,
                "拟合值": fit.slope * vx + fit.intercept,
                "残差": vy - (fit.slope * vx + fit.intercept),
            }
        )
    notes.insert(
        0,
        f"线性拟合  ·  {len(x)} 组 · 斜率 {fit.slope:.6g} · 截距 {fit.intercept:.6g} · R² {fit.rvalue**2:.6f}",
    )
    return (xlabel, ylabel), result, notes


def time_automatic(items, o):
    from voltlab.analysis.peaks.autopeak import detect_time

    lo, hi = number(o, "minDuration", 0.1), number(o, "maxDuration", 10)
    cut = number(o, "minCurrent") * 1e-6
    polarity = o.get("timeSign", "up")
    labels, lines, _ = scale_current(
        process(items, dict(o, mode="raw", scan="")), o.setdefault("paper", {})
    )
    rows = MeasuredRows(lines)
    rows.peaks = []
    notes = []
    unit = labels[1].split("(")[-1].rstrip(")")
    gain = unit_factor(unit, number(o, "area"))
    for index, ((name, (_, x, y, _)), (_, shown, ordinate, _)) in enumerate(zip(items, lines), 1):
        found = []
        hits = (
            (part.start, p)
            for part in phases.sections(name, x)
            if part.stop - part.start >= 2
            for p in detect_time(x[part], y[part], lo, hi, cut, polarity)
        )
        for offset, p in hits:
            left, right, j = offset + p.left, offset + p.right, offset + p.apex
            vx = shown[left : right + 1]
            base = np.interp(vx, x[[left, right]], y[[left, right]]) / gain
            found.append((vx, ordinate[left : right + 1], base, j - left, 1 if p.current > 0 else -1))
            stats = {
                "曲线": index,
                "峰序号": len(found),
                "方向": "向上" if p.current > 0 else "向下",
                "峰形": "计时峰",
                "最小峰宽 / s": lo,
                "最大峰宽 / s": hi,
                "阈值 / A": cut,
                "起点序号": left + 1,
                "峰点序号": j + 1,
                "终点序号": right + 1,
                "tp / s": x[j],
                "半高时间 / s": x[offset + p.half],
                "半高宽 / s": x[offset + p.trailing] - x[offset + p.half],
                "原始峰点电流 / A": y[j],
                "基线电流 / A": y[j] - p.current,
                "ip / A": p.current,
                "净峰高 / " + unit: p.current / gain,
                "峰面积类型": "Ap",
                "电量 / C": p.area,
            }
            rows.metrics.append((str(name), stats))
            notes.append(
                f"{index:02}  {name}  ·  第 {len(found)} 峰 · tp {x[j]:.6g} s · "
                f"ip {p.current:.6g} A · Ap {charge_text(p.area)}"
            )
        rows.peaks.append(found)
        if not found:
            notes.append(f"{index:02}  {name}  ·  未检出符合条件的峰")
    return labels, rows, notes


def automatic(items, o):
    """Find peaks on unshifted, unscaled data; annotate the displayed axes."""
    from voltlab.analysis.peaks.autopeak import detect

    if all(d[0] == "t" for _, d in items):
        return time_automatic(items, o)
    if any(d[0] != "E" for _, d in items):
        raise ValueError("自动寻峰适用于电位扫描或计时电流")
    if number(o, "r") or o.get("cycle"):
        raise ValueError("自动寻峰使用原始分段，请清空 iR 和圈号")
    span = number(o, "searchWidth", 0.5)
    if not 0 < span <= 100:
        raise ValueError("搜索宽度应大于 0 且不超过 100 V")
    labels, lines, _ = scale_current(
        process(items, dict(o, mode="raw", scan="")), o.setdefault("paper", {})
    )
    rows = MeasuredRows(lines)
    rows.peaks = []
    notes = []
    unit = labels[1].split("(")[-1].rstrip(")")
    gain = unit_factor(unit, number(o, "area"))
    for index, ((name, (_, x, y, _)), (_, shown, ordinate, _)) in enumerate(zip(items, lines), 1):
        technique = getattr(name, "technique", None)
        shape = o.get("peakShape", "method")
        if shape == "method":
            shape = (
                "sigmoid"
                if technique == "NPV"
                else "gaussian"
                if technique in ("DPV", "DNPV", "SWV", "ACV", "SHACV")
                else "diffusion"
            )
        diffusive = shape == "diffusion"
        label = "扩散峰" if diffusive else "高斯峰"
        rate = getattr(name, "scan", None) if technique in ("CV", "LSV", "TAFEL") else None
        found = []
        for segment, sl in enumerate(peak_sections(name, x), 1):
            sx, sy = x[sl], y[sl]
            if len(sx) < 6:
                continue
            direction = "降电位" if sx[0] > sx[-1] else "升电位"
            polarity = scan_direction(name, o, sx)
            for p in detect(sx, sy, span, shape, polarity):
                left, right = sl.start + p.left, sl.start + p.right
                j = sl.start + p.apex
                if shape == "sigmoid":
                    xx, vx = x[left : right + 1], shown[left : right + 1]
                    q = sl.start + p.quarter
                    first = (y[left] + (p.base_end - y[left]) * (xx - xx[0]) / (xx[-1] - xx[0])) / gain
                    second = (
                        y[right] - (y[right] - p.upper_start) * (xx[-1] - xx) / (xx[-1] - xx[0])
                    ) / gain
                    found.append((vx, ordinate[left : right + 1], first, j - left, None, second))
                    stats = {
                        "曲线": index,
                        "扫描段": segment,
                        "方向": direction,
                        "找峰方向": "向上" if polarity == "up" else "向下",
                        "峰形": "S 形波",
                        "搜索宽度 / V": span,
                        "波位序号": j + 1,
                        "起点序号": left + 1,
                        "搜索终点序号": right + 1,
                        "原始 Ew / V": x[j],
                        "Ew / V": shown[j],
                        "四分之一波参考位置 / V": shown[q],
                        "原始波位电流 / A": y[j],
                        "前基线电流 / A": p.base,
                        "后基线电流 / A": p.base + p.current,
                        "iw / A": p.current,
                        "净波高 / " + unit: p.current / gain,
                    }
                    rows.metrics.append((str(name), stats))
                    notes.append(
                        f"{index:02}  {name}  ·  第 {segment} 段 {direction} · S 形波 · "
                        f"Ew {shown[j]:.6g} V · iw {p.current:.6g} A"
                    )
                    continue
                h = sl.start + p.half
                last = j if diffusive else right
                vx = shown[left : last + 1]
                base = (
                    y[left]
                    + (p.base_end - y[left]) * (x[left : last + 1] - x[left]) / (x[right] - x[left])
                ) / gain
                found.append((vx, ordinate[left : last + 1], base, j - left, 1 if p.current > 0 else -1))
                area = "Ah" if diffusive else "Ap"
                stats = {
                    "曲线": index,
                    "扫描段": segment,
                    "方向": direction,
                    "找峰方向": "向上" if polarity == "up" else "向下",
                    "峰形": label,
                    "搜索宽度 / V": span,
                    "峰点序号": j + 1,
                    "起点序号": left + 1,
                    "搜索终点序号": right + 1,
                    "原始 Ep / V": x[j],
                    "Ep / V": shown[j],
                    "Eh / V": shown[h],
                    "半高宽 / V": None if p.trailing is None else abs(x[sl.start + p.trailing] - x[h]),
                    "原始峰点电流 / A": y[j],
                    "基线电流 / A": y[j] - p.current,
                    "ip / A": p.current,
                    "净峰高 / " + unit: p.current / gain,
                    "峰面积类型": area,
                    "面积 / (V A)": p.area,
                    "扫速 / (mV/s)": rate,
                    "电量 / C": p.area * 1000 / rate if rate else None,
                }
                rows.metrics.append((str(name), stats))
                value = charge_text(stats["电量 / C"]) if rate else f"{p.area:.6g} V·A"
                notes.append(
                    f"{index:02}  {name}  ·  第 {segment} 段 {direction} · {label} · "
                    f"Ep {shown[j]:.6g} V · Eh {shown[h]:.6g} V · "
                    f"ip {p.current:.6g} A · {area} {value}"
                )
        rows.peaks.append(found)
        if not found:
            notes.append(f"{index:02}  {name}  ·  未检出符合条件的峰")
    return labels, rows, notes
