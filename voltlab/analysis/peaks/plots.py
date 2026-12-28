"""Special plots on the active sweep. Fit and export keep SI values alongside display units."""

import re

import numpy as np

from voltlab.analysis.core import number
from voltlab.analysis.peaks.autopeak import detect, rounded
from voltlab.analysis.convention import scan_direction
from voltlab.analysis.peaks.transforms import (
    crossing,
    current_difference,
    fit_line,
    graph_point,
    polarization,
    rp,
    scalar,
    semilog,
)
from voltlab.analysis.measure import MeasuredRows, branches
from voltlab.reporting.paper import scale_current

KINDS = {
    "rate": "峰电流与扫速",
    "sqrt": "峰电流与扫速平方根",
    "log": "峰电位与扫速对数",
    "levich": "Levich 图",
    "kl": "Koutecký–Levich 图",
    "rp": "极化电阻",
    "wave": "半对数图",
}
SPEEDS = {"rate", "sqrt", "log"}
ROTATION = {"levich", "kl"}


def segment(name, data, i):
    k, x, y, _ = data
    if k != "E" or len(x) != len(y) or len(x) < 3 or not np.isfinite([x, y]).all():
        raise ValueError("请选择电位扫描数据")
    spans = branches(x)
    if not 1 <= i <= len(spans):
        raise ValueError(f"{name} 只有 {len(spans)} 段")
    sl = spans[i - 1]
    end = sl.stop - int(sl.stop < len(x) and getattr(name, "technique", None) in ("CV", "TAFEL", "SCV"))
    if end - sl.start < 3:
        raise ValueError(f"{name} 所选段尚无足够数据")
    return x[sl.start : end], y[sl.start : end], len(spans)


def window(o, shift, x):
    a, b = [str(o.get(key, "")).strip() for key in ("graphLow", "graphHigh")]
    if bool(a) != bool(b):
        raise ValueError("请填齐窗口两端，或同时留空使用整段")
    if not a:
        return scalar(min(x)), scalar(max(x))
    low = scalar(number(o, "graphLow") - shift)
    high = scalar(number(o, "graphHigh") - shift)
    if low >= high:
        raise ValueError("电位窗口上限须高于下限")
    return low, high


def first_peak(name, x, y, lo, hi, o, kind):
    span = number(o, "searchWidth", 0.5)
    if not 0 < span <= 100:
        raise ValueError("搜索宽度应大于 0 且不超过 100 V")
    shape = o.get("peakShape", "method") if kind in SPEEDS else "sigmoid"
    if shape == "method":
        shape = "diffusion"
    direction = scan_direction(name, o, x)
    peaks = [
        p for p in detect(x, y, span, shape, direction) if p.current and lo <= scalar(x[p.apex]) <= hi
    ]
    if not peaks:
        raise ValueError(
            f"{name} · 窗口内未找到有效"
            + ("波" if shape == "sigmoid" else "峰")
            + "，请核对扫描段、方向和窗口"
        )
    return peaks[0], len(peaks), shape


def speeds(items, o, rpm):
    key = "graphRPM" if rpm else "graphRates"
    raw = str(o.get(key, "")).strip()
    if raw:
        parts = re.split(r"[,，;；\s]+", raw)
        values = [number({"v": s}, "v") for s in parts]
    else:
        values = [0 if rpm else getattr(n, "scan", None) or 0 for n, d in items]
    if len(values) != len(items) or not all(0 < v <= 1.0e9 for v in values):
        raise ValueError(
            "请按所选文件的顺序，每条曲线填写一个正" + ("转速（rpm）" if rpm else "扫速（mV/s）")
        )
    return values


def scaled(name, x, y, o, density=False):
    """Use a factor relative to A (or A/cm²), including for fit coefficients."""
    ylabel = "Current density (mA cm⁻²)" if density else "Current (A)"
    paper = o.setdefault("paper", {})
    paper.setdefault("unit", "auto")
    labels, lines, _ = scale_current(
        (("", ylabel), [(name, x, y * (1000 if density else 1), None)], []), paper
    )
    gain = {"A": 1, "mA": 1.0e3, "µA": 1.0e6, "nA": 1.0e9, "pA": 1.0e12}[paper["unit"]]
    return labels[1], lines[0][2], gain


def calculate(items, o):
    kind = o.get("graphKind", "sqrt")
    if kind not in KINDS or not items:
        raise ValueError("请选择曲线和特征图")
    if number(o, "r") or o.get("cycle"):
        raise ValueError("特征图按采集电位分段，请清空 iR 和圈号")
    if kind in ("rp", "wave") and len(items) != 1:
        raise ValueError("请单选一条曲线，逐段检查窗口与拟合")
    index = number(o, "graphSegment", 1)
    if not index.is_integer() or index < 1:
        raise ValueError("扫描段号必须是正整数")
    index = int(index)
    area, shift = number(o, "area"), number(o, "shift")
    if area < 0 or (o.get("area") and not area):
        raise ValueError("请填写有效电极面积或留空")
    elabel = "Potential (V vs. RHE)" if o.get("shift") else "Potential (V, raw ref)"
    rows = MeasuredRows([])
    notes = []
    rows.points = []
    rows.segments = min(len(branches(d[1])) for _, d in items)
    label = KINDS[kind]
    dx = dy = 0.0
    gain = 1.0
    if kind in ("rp", "wave"):
        name, data = items[0]
        x, y, _ = segment(name, data, index)
        stats = {"扫描段": index}
        if kind == "rp":
            tech = getattr(name, "technique", None)
            if tech and tech not in ("LSV", "CV", "TAFEL"):
                raise ValueError("极化电阻需要连续极化扫描，请选择 LSV 数据")
            width = number(o, "graphWidth", 30) / 1000
            raw_center = (
                number(o, "graphCenter") - shift if str(o.get("graphCenter", "")).strip() else None
            )
            c, u, v = polarization(x, y, width, area, raw_center)
            zero = crossing(v)
            dx = shift
            ylabel, shown, gain = scaled(name, u, v, o, bool(area))
            labels = elabel, ylabel
            stats.update(
                {
                    "中心电位 / V": c + dx,
                    "总宽 / mV": width * 1000,
                    "过零采样电位 / V": None if zero is None else float(u[zero] + dx),
                    "面积 / cm²": area or None,
                    "采样点": len(u),
                }
            )
            notes.append(f"{name}  ·  中心 {c + dx:.6g} V · 总宽 {width * 1000:g} mV · {len(u)} 个点")
            if zero is None:
                notes.append("选区未过零  ·  拟合仅反映所选局部斜率")
        else:
            lo, hi = window(o, shift, x)
            peak, count, _ = first_peak(name, x, y, lo, hi, o, kind)
            legacy = o.get("graphLog") == "chi"
            u, v, dropped, slope = semilog(x, y, peak, lo, hi, legacy)
            dy = shift
            shown = v + dy
            labels = "log₁₀ [(iₗ − i) / i]", elabel
            stats.update(
                {
                    "Ew / V": scalar(x[peak.apex]) + dy,
                    "波高 / A": peak.current,
                    "波前斜率 / A V⁻¹": slope,
                    "候选波数": count,
                    "替代点数" if legacy else "排除点数": dropped,
                    "采样点": len(u),
                }
            )
            notes.append(f"{name}  ·  Ew {stats['Ew / V']:.6g} V · 波高 {peak.current:.6g} A")
            notes.append(
                ("CHI 兼容  ·  替代了 " if legacy else "有效比值  ·  排除了 ")
                + f"{dropped} 个不可取对数的点 · {len(u)} 点入图"
            )
        rows.metrics.append((str(name), stats))
    else:
        techs = {getattr(n, "technique", None) for n, _ in items}
        if len(techs) > 1 or techs - {None, "CV", "LSV"}:
            raise ValueError("峰参数图请选同方法的 CV 或 LSV 数据")
        rotation = kind in ROTATION
        two = rotation and o.get("graphSource") == "pair"
        values = speeds(items, o, rotation)
        directions = set()
        signs = set()
        pairs = []
        for seq, ((name, data), value) in enumerate(zip(items, values, strict=True), 1):
            x, y, _ = segment(name, data, index)
            ascending = bool(x[-1] > x[0])
            directions.add(ascending)
            lo, hi = window(o, shift, x)
            stats = {
                "曲线": seq,
                "扫描段": index,
                "方向": "升电位" if ascending else "降电位",
                "转速 / rpm" if rotation else "扫速 / mV s⁻¹": value,
            }
            if two:
                if not str(o.get("graphLow", "")).strip():
                    raise ValueError("请填写取电流差的两个电位")
                j, k, current = current_difference(x, y, lo, hi)
                ep = 0.0
                stats.update(
                    {
                        "实际低电位 / V": scalar(x[j]) + shift,
                        "实际高电位 / V": scalar(x[k]) + shift,
                        "绝对电流差 / A": current,
                    }
                )
            else:
                peak, count, shape = first_peak(name, x, y, lo, hi, o, kind)
                ep = scalar(x[peak.apex])
                current = peak.current
                signs.add(np.sign(current))
                stats.update(
                    {
                        "波位 / V" if shape == "sigmoid" else "峰电位 / V": ep + shift,
                        "有符号净高 / A": current,
                        "候选数": count,
                        "段内点号": peak.apex + 1,
                    }
                )
            pair = graph_point(kind, value / 1000, value, current, ep)
            pairs.append(pair)
            rows.metrics.append((str(name), stats))
        if len(directions) > 1 or len(signs) > 1:
            raise ValueError("扫描方向或峰方向不一致，请分组分析")
        u, v = np.array(pairs).T
        name = "Waves" if rotation else "Peaks"
        xlabel = {
            "rate": "Scan rate (V/s)",
            "sqrt": "√[v / (V/s)]",
            "log": "log₁₀ [v / (V/s)]",
            "levich": "√[ω / (rad/s)]",
            "kl": "1 / √[ω / (rad/s)]",
        }[kind]
        if kind == "log":
            dy = shift
            shown = v + dy
            ylabel = elabel
        elif kind == "kl":
            shown = v
            ylabel = "1 / |Δi| (A⁻¹)" if two else "1 / |iₗ| (A⁻¹)"
        else:
            ylabel, shown, gain = scaled(name, u, v, o)
            ylabel = ylabel.replace("Current", ("|Δi|" if two else "|iₗ|") if rotation else "|iₚ|")
        labels = xlabel, ylabel
        if two:
            notes.append("两点法  ·  取实际电位最近的内部采样点 · 电流差取绝对值")
        else:
            notes.append("峰选择  ·  按采集顺序取窗口内首个有效信号 · 第 " + str(index) + " 段")
        if area and kind != "log":
            notes.append("使用总电流  ·  峰参数图未除以面积")
    display_x = u + dx
    rows.append((str(name), display_x, shown, None))
    rows.special = {
        "kind": kind,
        "title": label,
        "count": len(u),
        "label": labels,
        "files": [n for n, _ in rows.metrics],
    }
    fit_requested = kind == "rp" or o.get("graphFit", "on") != "off"
    coeffs = None
    if fit_requested:
        if len(u) < 3 or (kind in SPEEDS | ROTATION and len(np.unique(u)) < 3):
            notes.insert(0, "暂不拟合  ·  至少需要三个不同的横坐标")
        elif not np.ptp(u) or not np.ptp(v):
            if kind == "rp":
                raise ValueError("电流或电位无变化，无法计算极化电阻")
            notes.insert(0, "暂不拟合  ·  所选点没有足够的变化")
        else:
            slope, intercept, r = fit_line(u, v)
            m = slope * gain
            b = intercept * gain + dy - dx * m
            rows.fit = (m, b, r * r)
            coeffs = (slope, intercept, r)
            rows.special.update(fit=rows.fit, r=r)
            notes.insert(0, f"{label}  ·  斜率 {m:.7g} · 截距 {b:.7g} · R² {r * r:.6f}")
            if kind == "rp":
                unit = "Ω cm²" if area else "Ω"
                resistance = rp(slope)
                rows.special.update(resistance=resistance, resistanceUnit=unit)
                rows.metrics[0][1]["Rp / " + unit] = resistance
                notes.insert(0, f"极化电阻  ·  Rp {resistance:.7g} {unit}")
    if not rows.fit:
        rows.special["reason"] = notes[0] if fit_requested else "未启用线性拟合"
    # Store fitted values and residuals in displayed units. Never substitute
    # a measurement for a missing fit or scale the stored raw current in place.
    for j, (a, b) in enumerate(zip(display_x, shown, strict=True)):
        predicted = None if rows.fit is None else rows.fit[0] * a + rows.fit[1]
        row = (
            float(a),
            float(b),
            None if predicted is None else float(predicted),
            None if predicted is None else float(b - predicted),
        )
        rows.points.append(row)
        if kind in SPEEDS | ROTATION:
            rows.metrics[j][1].update(dict(zip(("图 X", "图 Y", "拟合值", "残差"), row)))
    rows.special["nativeUnit"] = {
        "rp": "x = V, y = A/cm²" if area else "x = V, y = A",
        "wave": "x = log₁₀[(iₗ − i) / i], y = V",
        "rate": "x = V/s, y = A",
        "sqrt": "x = √[v / (V/s)], y = A",
        "log": "x = log₁₀[v / (V/s)], y = V",
        "levich": "x = √[ω / (rad/s)], y = A",
        "kl": "x = 1 / √[ω / (rad/s)], y = 1/A",
    }[kind]
    rows.native_line = coeffs
    return labels, rows, notes
