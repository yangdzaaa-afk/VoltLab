"""Bridge freehand CHI measurements to live previews, saved sessions and spreadsheets."""

import json

import numpy as np

from voltlab.analysis.core import charge_text, number, process
from voltlab.analysis.measure import MeasuredRows, branches, unit_factor
from voltlab.analysis.peaks.manual_peak import mark
from voltlab.reporting.paper import scale_current

SHAPES = {"gaussian": "高斯峰", "diffusion": "扩散峰", "sigmoid": "S 形波"}


def scopes(kind, x, name):
    if kind == "t":
        if np.any(np.diff(x) < 0):
            raise ValueError("请先按采集时间排列曲线")
        return [slice(0, len(x))]
    if not len(x) or not np.any(np.diff(x)):
        return [slice(0, len(x))]

    def adjust(sl):
        stop = sl.stop - int(
            sl.stop < len(x) and getattr(name, "technique", None) in ("CV", "TAFEL", "SCV")
        )
        return slice(sl.start, stop)

    return [adjust(sl) for sl in branches(x)]


def measurement(entry, x, y, section, shift, name, kind, gain, unit, index):
    t = entry["shape"]
    sx = x[section]
    sy = y[section]
    if len(sx) < 2:
        raise ValueError("当前扫描段采样点不足")
    drawn = entry["lines"]
    if t == "sigmoid" and len(drawn) == 1:
        raise ValueError("已有一条基线，请补画另一侧的平台或波前基线")
    m = mark(sx, sy, t, drawn)
    first, last, j = [section.start + pos for pos in (m.first, m.last, m.apex)]
    wave = t == "sigmoid"
    ix = entry["trace"] + 1
    label = "iw" if wave else "ip"
    axis = "V" if kind == "E" else "s"
    px = ("E" if kind == "E" else "t") + ("w" if wave else "p")
    value = m.height / gain
    stats = {
        "曲线": ix,
        "标注": index,
        "扫描段": entry["segment"],
        "峰形": SHAPES[t],
        "起点序号": first + 1,
        "终点序号": last + 1,
        "位置序号": j + 1,
        px + " / " + axis: float(x[j] + shift),
        "峰位处信号 / A": float(y[j]),
        "基线电流 / A": m.base,
        label + " / A": m.height,
        ("净波高 / " if wave else "净峰高 / ") + unit: value,
    }
    if kind == "E":
        stats["原始 " + px + " / V"] = float(x[j])
    info = [f"{px}  {x[j] + shift:.7g} {axis}", f"{label}  {value:.7g} {unit}"]
    if wave:
        stats["平台处基线 / A"] = m.base + m.height
    else:
        h = m.half + section.start
        stats["半高位置序号"] = h + 1
        stats[("Eh / V" if kind == "E" else "半高时间 / s")] = float(x[h] + shift)
        info.append(("Eh" if kind == "E" else "半高时间") + f"  {x[h] + shift:.7g} {axis}")
        if m.other is not None:
            width = abs(float(x[m.other + section.start] - x[h]))
            stats["半高宽 / " + axis] = width
            info.append(f"半高宽  {width:.7g} {axis}")
        area_key = "Ah" if t == "diffusion" else "Ap"
        stats[area_key + " / " + axis + "·A"] = m.area
        rate = getattr(name, "scan", None)
        tech = getattr(name, "technique", None)
        q = None
        if kind == "E" and tech in ("CV", "LSV") and rate and rate > 0:
            stats["扫速 / (mV/s)"] = rate
            q = m.area * 1000 / rate
        if kind == "t" and tech not in ("DPA", "DDPA"):
            q = m.area
        if q is not None:
            stats["净电量 / C"] = q
        info.append(area_key + "  " + (charge_text(q) if q is not None else f"{m.area:.6g} {axis}·A"))
        if j in (first, last):
            info.append("峰顶位于选区端点，请检查基线")
            stats["峰顶在边界"] = 1
    for i, line in enumerate(drawn):
        for p, (u, v) in enumerate(zip(line[::2], line[1::2])):
            k = f"基线 {i + 1} 端点 {p + 1}"
            stats[k + " 原始横坐标 / " + axis] = float(u)
            stats[k + " / A"] = float(v)
    return m, first, last, j, stats, info


def calculate(items, o, preview):
    kind = items[0][1][0]
    if kind not in ("t", "E") or any(d[0] != kind for _, d in items):
        raise ValueError("手动画线适用于电位扫描或计时电流")
    shift = number(o, "shift") if kind == "E" else 0.0
    labels, lines, _ = scale_current(
        process(items, dict(o, mode="raw", r="", cycle="", scan="")), o.setdefault("paper", {})
    )
    unit = labels[1].split("(")[-1].rstrip(")")
    gain = unit_factor(unit, number(o, "area"))
    rows = MeasuredRows(lines)
    rows.manual = []
    data = o.get("manualData") or []
    if isinstance(data, str):
        data = json.loads(data)
    if not isinstance(data, list) or len(data) > 120:
        raise ValueError("每张图最多标注 120 项")
    target = int(o.get("manualCurve") or 0)
    segment = int(o.get("manualSegment") or 1)
    if not 0 <= target < len(items) or segment < 1:
        raise ValueError("请选取有效的曲线与扫描段")
    groups = [scopes(kind, d[1], name) for name, d in items]
    rows.segments = len(groups[target])
    rows.focus = None
    warnings = []
    if segment <= rows.segments:
        chosen = groups[target][segment - 1]
        if o.get("manualFocus", "active") == "active" and (len(items) > 1 or rows.segments > 1):
            rows.focus = target, chosen
    else:
        warnings.append("当前只有 " + str(rows.segments) + " 段，请选择已有扫描段")
    results = []
    for i, entry in enumerate(data, 1):
        trace = entry["trace"]
        seg = entry["segment"]
        if (
            not isinstance(trace, int)
            or not 0 <= trace < len(items)
            or not isinstance(seg, int)
            or seg < 1
        ):
            raise ValueError("画线记录的曲线或段号无效")
        name, (_, x, y, _) = items[trace]
        shape = entry["shape"]
        if shape not in SHAPES:
            raise ValueError("画线记录的峰形无效")
        record = dict(title=f"{i:02}  {name} · 第 {seg} 段 · {SHAPES[shape]}", trace=trace)
        results.append(record)
        if entry.get("through", 0) > len(x):
            warnings.append(f"标注 {i} 等待采集至第 {entry['through']} 点")
            record["error"] = warnings[-1]
            continue
        if seg > len(groups[trace]):
            warnings.append(f"标注 {i} 等待第 {seg} 段数据")
            record["error"] = warnings[-1]
            continue
        section = groups[trace][seg - 1]
        drawing = dict(trace=trace, lines=[])
        rows.manual.append(drawing)
        for line in entry["lines"]:
            if len(line) != 4 or not np.isfinite(line).all():
                raise ValueError("请填写完整的基线坐标")
            v = np.asarray(line, float)
            drawing["lines"].append((v[::2] + shift, v[1::2] / gain))
        try:
            m, first, last, j, stats, info = measurement(
                entry, x, y, section, shift, name, kind, gain, unit, i
            )
        except ValueError as exc:
            warnings.append(f"标注 {i} · {exc}")
            record["error"] = str(exc)
            continue
        record.update(details=info, short=f"第 {seg} 段  " + info[0] + " · " + info[1], through=last + 1)
        rows.metrics.append((str(name), stats))
        drawing.update(
            v=x[first : last + 1] + shift,
            y=y[first : last + 1] / gain,
            j=j - first,
            base=m.background.astype(float) / gain,
            peak=m.height / gain,
            top=None if m.plateau is None else m.plateau.astype(float) / gain,
            half=None if m.half is None else m.half - m.first,
            diff=shape == "diffusion",
        )
    rows.hand = dict(
        shift=shift,
        gain=gain,
        unit=unit,
        axis="V vs. RHE" if kind == "E" else "s",
        count=rows.segments,
        results=results,
    )
    rows.warning = " · ".join(warnings[:2]) or ("" if data else "按住鼠标左键，拖出一条基线")
    if not preview and rows.warning:
        raise ValueError(rows.warning)
    if not preview and not data:
        raise ValueError("请先在图上拖动绘制基线")
    notes = ["  ·  ".join([r["title"], *r.get("details", [r.get("error", "")])]) for r in results]
    return labels, rows, notes


def plot(ax, rows, colors):
    for rec in rows.manual:
        color = colors[rec["trace"]]
        for a, b in rec["lines"]:
            ax.plot(a, b, marker="s", markersize=5.8, lw=1.8, zorder=6, color="#0c8272")
        if "v" not in rec:
            continue
        v, y, j, base, top = rec["v"], rec["y"], rec["j"], rec["base"], rec["top"]
        if top is None:
            stop = j + 1 if rec["diff"] else len(v)
            ax.fill_between(
                v[:stop],
                y[:stop],
                base[:stop],
                where=(y[:stop] - base[:stop]) * rec["peak"] > 0,
                color=color,
                alpha=0.12,
                interpolate=True,
            )
            k = rec["half"]
            ax.plot(
                v[k],
                y[k],
                marker="o",
                markerfacecolor="white",
                markeredgewidth=1.4,
                markeredgecolor=color,
                markersize=7,
                zorder=6,
            )
        else:
            for line in (base, top):
                ax.plot(v, line, ls="--", lw=1.5, color="#0c8272")
        ax.vlines(v[j], base[j], base[j] + rec["peak"], color=color, linewidth=2, zorder=6)
        ax.plot(v[j], y[j], marker="o", color=color, markersize=8, markeredgecolor="white", zorder=6)
