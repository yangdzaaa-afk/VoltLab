"""Instrument checks have their own voltage scale, separate from sample chemistry."""

import numpy as np

from voltlab.data.reference import reference


def internal(name):
    return (getattr(name, "metadata", None) or {}).get("内置电阻") is True


def we1(name):
    return "外接模拟电解池" in (getattr(name, "metadata", None) or {})


def guard(items, options):
    """Keep both passive loads native. Only the internal resistor gets bench statistics."""
    if any(we1(n) for n, _ in items):
        if not all(we1(n) and not internal(n) for n, _ in items):
            raise ValueError("外接 WE1 模拟电解池不能与样品或内置电阻混用")
        options.update(basis="original", shift="", area="", r="", currentSign="record")
        options.pop("ref", None)
        options.pop("conditionsFrom", None)
        return False
    marked = [internal(n) for n, _ in items]
    if not any(marked):
        return False
    if not all(marked):
        raise ValueError("请分开选择内置电阻测试和样品数据，二者使用不同电位基准")
    options.update(shift="", area="", r="", currentSign="record")
    options.pop("ref", None)
    options.pop("conditionsFrom", None)
    options.pop("basis", None)
    return True


def channels(rows):
    """Short names only for distinct channels of a single recording."""
    if len(rows) < 2 or not all(internal(row[0]) for row in rows):
        return ()
    origin = rows[0][0].metadata.get("开始时间")
    if not origin or any(row[0].metadata.get("开始时间") != origin for row in rows):
        return ()
    names = tuple(row[0].metadata.get("通道") for row in rows)
    if any(type(s) is not str or not s for s in names) or len(set(names)) != len(names):
        return ()
    return names


def presentation(labels, rows, o):
    labels = tuple(
        label.replace("Potential (V, raw ref)", "Applied potential (V)").replace(
            "Potential (V vs. RHE)", "Applied potential (V)"
        )
        for label in labels
    )
    # Scale the entire display data set, not just tick labels. Cursor, ranges,
    # annotations, exports and tabulated coordinates must use the same units.
    # Analytical overlays and interval inputs retain their native V convention.
    if labels[0] == "Applied potential (V)" and o.get("mode", "raw") == "raw" and type(rows) is list:
        return ("Applied potential (mV)", labels[1]), [(n, x * 1000, y, f) for n, x, y, f in rows]
    return labels, rows


def statistics(items):
    """Always computed on the currently visible raw prefix, never a smoothed trace."""
    if len(items) != 1:
        names = channels(items)
        if names:
            return dict(traces=len(items), method=items[0][0].technique, channels=names)
        return {"traces": len(items)}
    name, (kind, x, y, frequencies) = items[0]
    meta = name.metadata
    result = dict(
        traces=1,
        method=name.technique,
        n=len(x),
        state=meta.get("接收状态"),
        start=meta.get("起始电位 / mV"),
        rate=meta.get("扫速 / (mV/s)"),
        width=meta.get("扫描范围 / mV"),
        step=meta.get("采样间隔 / s"),
        target=meta.get("连接位置"),
    )
    if not len(x) or meta.get("溢出点数") or not np.all(np.isfinite(y)) or not np.all(np.isfinite(x)):
        return result
    if kind == "E" and name.technique == "HMV":
        # The demodulated half-difference cannot be treated as a DC I/V slope.
        result.update(
            hmv=True, last=float(y[-1] * 1e9), mean=float(np.mean(y) * 1e9), bias=float(x[-1] * 1e3)
        )
        return result
    if kind == "E" and name.technique == "FTACV":
        # The X axis is DC bias, not the voltage across the resistor. A
        # straight-line fit of the AC current vs bias would be misleading.
        return result
    if kind == "t" and name.technique == "SSF":
        fields = getattr(name, "source", {}) or {}
        keys = ("程序段号", "设定电位 / mV", "阶跃段内累积电量 / C", "当前点间隔 / ms")
        if not all(k in fields and len(fields[k]) >= len(x) for k in keys):
            return result
        i = len(x) - 1
        phases = fields[keys[0]][: i + 1]
        phase = int(phases[-1])
        v = y[np.asarray(phases) == phase]
        result.update(
            ssf=True,
            phase=phase,
            sweep=bool(phase % 2),
            stepMv=float(fields[keys[1]][i]),
            segmentCount=len(v),
            segmentMean=float(np.mean(v) * 1e6),
            last=float(v[-1] * 1e6),
            charge=None if phase % 2 else float(fields[keys[2]][i] * 1e6),
            step=float(fields[keys[3]][i] / 1000),
        )
        return result
    if kind == "Z" and name.technique == "IMP":
        mag = name.source.get("幅值 / Ω")
        phase = name.source.get("相位 / °")
        if mag is not None and phase is not None and frequencies is not None:
            result.update(
                frequency=float(frequencies[-1]),
                impedance=float(mag[len(x) - 1]),
                angle=float(phase[len(x) - 1]),
                real=float(x[-1]),
                imaginary=float(-y[-1]),
            )
        return result
    if kind in ("ZT", "ZE") and name.technique in ("IMPE", "IMPT"):
        mag = name.source.get("幅值 / Ω")
        phase = name.source.get("相位 / °")
        if mag is not None and phase is not None and len(mag) >= len(x) and len(phase) >= len(x):
            result.update(
                frequency=meta.get("频率 / Hz"),
                label=meta.get("通道"),
                impedance=float(mag[len(x) - 1]),
                angle=float(phase[len(x) - 1]),
                last=float(y[-1]),
                mean=float(np.mean(y)),
            )
        return result
    if meta.get("周期 / ms") and name.technique in (
        "SWV",
        "NPV",
        "DPV",
        "DNPV",
        "DPA",
        "DDPA",
        "TPA",
        "ACV",
        "SHACV",
    ):
        result.update(
            pulse=meta["周期 / ms"],
            frequency=meta.get("频率 / Hz"),
            harmonic=meta.get("提取谐波"),
            sequence=meta.get("电位序列 / mV"),
            label=meta.get("通道"),
            mean=float(np.mean(y) * 1e6),
            last=float(y[-1] * 1e6),
        )
        return result
    levels = meta.get("阶跃序列 / mV")
    if name.technique == "STEP" and kind == "t":
        counts = meta.get("各段点数")
        holds = meta.get("各段时长 / ms")
        cycles = meta.get("循环次数")
        q = (getattr(name, "source", None) or {}).get("接收累积电量 / C")
        if (
            not all(isinstance(a, (list, tuple)) for a in (levels, counts, holds))
            or not 1 <= len(counts) <= 12
            or len(levels) != len(counts)
            or len(holds) != len(counts)
            or any(type(k) is not int or k <= 0 for k in (*counts, *holds))
            or any(type(v) is not int for v in levels)
            or type(cycles) is not int
            or cycles < 1
            or q is None
            or np.ndim(q) != 1
            or len(q) < len(x)
            or len(y) != len(x)
            or not np.isfinite(q[len(x) - 1])
        ):
            return result
        # Point at each dwell end belongs to that dwell, not the next one.
        cycle, pos = divmod(len(x) - 1, sum(counts))
        if cycle >= cycles:
            return result
        for phase, num in enumerate(counts):
            if pos < num:
                result.update(
                    levels=levels,
                    cycle=cycle + 1,
                    cycles=cycles,
                    phase=phase + 1,
                    hold=holds[phase],
                    stepMv=levels[phase],
                    segmentCount=pos + 1,
                    segmentSize=num,
                    segmentMean=float(np.mean(y[-(pos + 1) :]) * 1e6),
                    charge=float(q[len(x) - 1] * 1e6),
                )
                break
            pos -= num
        return result
    per = meta.get("每段点数")
    if name.technique in ("CA", "CC") and levels and type(per) is int and per > 0:
        phase = (len(x) - 1) // per
        if phase < len(levels):
            values = y if kind == "t" else name.source.get("电流 / A")
            q = y if kind == "C" else name.source.get("接收累积电量 / C")
            if values is not None and q is not None and len(values) >= len(x) and len(q) >= len(x):
                result.update(
                    levels=levels,
                    phase=phase + 1,
                    hold=meta.get("脉宽 / ms"),
                    segmentMean=float(np.mean(values[phase * per : len(x)]) * 1e6),
                    charge=float(q[len(x) - 1] * 1e6),
                )
        return result
    if kind == "t":
        result.update(mean=float(np.mean(y) * 1e6))
        if len(y) > 1:
            result["sigma"] = float(np.std(y, ddof=1) * 1e6)
    elif kind == "E" and len(x) >= 4 and np.ptp(x) >= 0.0029:
        # Free intercept: offset current is not assumed to be zero.
        u = x - np.mean(x)
        v = y - np.mean(y)
        g = float(np.dot(u, v) / np.dot(u, u))
        if g > 1e-12:
            result.update(resistance=1 / g, intercept=float((np.mean(y) - g * np.mean(x)) * 1e6))
    return result


def phase_level(name):
    """Nominal step of an internal DDPA channel. Independent of measured current."""
    labels = ("通道 1", "通道 2", "通道 3", "通道 4")
    if not internal(name) or getattr(name, "technique", None) != "DDPA":
        return None
    m = name.metadata
    positions = m.get("采样步骤")
    levels = m.get("电位序列 / mV")
    if (
        not isinstance(positions, (tuple, list))
        or not isinstance(levels, (tuple, list))
        or len(positions) != 4
        or m.get("通道") not in labels
    ):
        return None
    index = positions[labels.index(m["通道"])]
    if type(index) is not int or not 1 <= index <= len(levels):
        return None
    value = levels[index - 1]
    return value if type(value) in (int, float) and abs(value) <= 10 else None


def segment_curves(items, options):
    """Split a mixed trace on the actual segment numbers, including partial records."""
    if len(items) != 1 or options.get("recipe"):
        raise ValueError("请只选一条 SSF 原始记录，并停用处理步骤")
    name, (kind, x, y, _) = items[0]
    bench = internal(name)
    timed = "分段时序" in (getattr(name, "metadata", None) or {})
    if not (bench or timed) or kind != "t" or getattr(name, "technique", None) != "SSF":
        raise ValueError("请选择包含分段信息的 SSF 记录")
    fields = getattr(name, "source", {}) or {}
    sweep = options["mode"] == "ssfSweep"
    axis = "设定电位 / mV" if sweep else "段内时间 / s"
    if any(k not in fields or len(fields[k]) < len(x) for k in (axis, "程序段号")):
        raise ValueError("记录缺少 SSF 坐标或段号")
    phase = np.asarray(fields["程序段号"][: len(x)])
    if not np.all(np.isin(phase, np.arange(1, 13))) or np.any(np.diff(phase) < 0):
        raise ValueError("SSF 段号或次序有误")
    xx = np.asarray(fields[axis][: len(x)])
    xlabel = "Applied potential (mV)" if sweep else "Time in step (s)"
    if sweep and not bench:
        shift = reference(options["ref"]) if options.get("ref") else None
        xx = xx / 1000 + (shift or 0)
        xlabel = "Potential (V vs. RHE)" if shift is not None else "Potential (V vs. Ref.)"
    rows, notes = [], []
    label = "扫描" if sweep else "阶跃"
    for number in range(1 if sweep else 2, 13, 2):
        mask = phase == number
        if not np.any(mask):
            continue
        u, i = xx[mask], y[mask]
        title = f"{label} {number}"
        rows.append((title, u, i, None))
        notes.append(f"{title} · {len(u)} 点  ·  最小 {i.min():.5g} / 最大 {i.max():.5g} A")
    if not rows:
        raise ValueError(f"当前记录还没有{label}段的读数，可切回整场时间曲线")
    return (xlabel, "Current (A)"), rows, notes
