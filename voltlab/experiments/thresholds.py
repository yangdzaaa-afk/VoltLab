"""Review recorded traces against threshold settings, with no device interaction."""

import numpy as np

from voltlab.data import be


def crosses(values, threshold, mode):
    if mode not in ("charge", "above", "below") or not np.isfinite(threshold) or threshold < 0:
        raise ValueError("阈值模式或数值无效")
    a = np.abs(np.asarray(values, dtype=np.float32))
    return a <= np.float32(threshold) if mode == "below" else a >= np.float32(threshold)


def charge_series(name, d):
    k, x, y, _ = d
    if k == "C":
        return y, "记录电量"
    source = getattr(name, "source", None) or {}
    for key, title in (("接收累积电量 / C", "接收累积电量"), ("原表电量 / C", "原表电量")):
        if key in source:
            try:
                values = np.asarray(source[key])
            except (TypeError, ValueError):
                continue
            if values.ndim == 1 and len(values) >= len(x):
                return values[: len(x)], title
    if k != "t" or getattr(name, "technique", None) not in ("i-t", "BE", "CA", "STEP"):
        return None, None
    if len(x) < 2 or min(np.diff(x)) <= 0:
        return None, None
    # Include the first interval only when the data start at exactly one
    # sample period. Do not assume an origin for an interrupted recording.
    dt = np.diff(x)
    if not np.isclose(x[0], dt[0], rtol=1e-5) or not np.allclose(dt, dt[0], rtol=1e-5):
        return None, None
    return np.cumsum(y) * dt[0], "由原始电流估算"


def _overflow_before(name, count):
    """A later clipped point does not invalidate an earlier comparison."""
    source = getattr(name, "source", None) or {}
    flags = source.get("溢出标志")
    if flags is not None:
        try:
            flags = np.asarray(flags)
            if flags.ndim == 1 and len(flags) >= count:
                return bool(np.any(flags[:count]))
        except (TypeError, ValueError):
            return True
    # If only aggregate quality metadata is available, the occurrence
    # cannot safely be located in an earlier prefix.
    meta = getattr(name, "metadata", None) or {}
    try:
        return float(meta.get("溢出点数", 0)) > 0
    except (TypeError, ValueError):
        return True


def charge_limit(name, d, plan, threshold):
    """Classify the available evidence; never infer actual device termination.

    The original comparison is |Q| >= threshold, including equality. Use
    original cumulative charge before any derived display processing, and
    distinguish absent/malformed evidence from a valid value below the limit.
    """
    from voltlab.experiments.methods import CODES

    if not np.isfinite(threshold) or threshold < 0:
        raise ValueError("累计电量限值应为有限非负值")
    desc = f"|Q| ≥ {threshold:g} C"
    common = dict(test=desc, unit="C", threshold=threshold, hardwareStopConfirmed=False)

    def unavailable(reason):
        return dict(
            **common,
            status="unavailable",
            source="不可核对",
            text=f"{desc} · 无法核对：{reason}。不判断达限或停机。",
        )

    k, x, y, _ = d
    method = plan.get("tech")
    actual = getattr(name, "technique", None)
    if method and actual and actual != CODES.get(method, method.upper()):
        return unavailable("记录方法与设定条件不一致")
    signal, source = charge_series(name, d)
    if signal is None:
        return unavailable("缺少累计电量列，且原始电流记录不满足从首间隔起的等间隔估算")
    try:
        signal = np.asarray(signal, dtype=float)
        x = np.asarray(x, dtype=float)
    except (TypeError, ValueError, OverflowError):
        return unavailable("累计电量或原始坐标不能解析成有效数值")
    if (
        signal.ndim != 1
        or len(signal) != len(x)
        or not len(signal)
        or not np.isfinite(signal).all()
        or not np.isfinite(x).all()
    ):
        return unavailable("累计电量与原始坐标的点数或数值不完整")
    indices = np.flatnonzero(crosses(signal, threshold, "charge"))
    i = int(indices[0]) if len(indices) else len(signal) - 1
    clipped = _overflow_before(name, i + 1)
    quality = "clipped" if clipped else "estimated" if source == "由原始电流估算" else "recorded"
    caveat = (
        "；此前有量程溢出，真实电量不确定"
        if clipped
        else "；仅为原始电流估算"
        if quality == "estimated"
        else ""
    )
    evidence = dict(
        **common,
        source=source,
        quality=quality,
        status="reached" if len(indices) else "not_reached",
    )
    if not len(indices):
        evidence["lastValue"] = float(signal[-1])
        evidence["text"] = (
            f"{desc} · 当前记录值未达限，末点 {source} {signal[-1]:.6g} C{caveat}；不代表仪器已自动停止。"
        )
        return evidence
    coordinate = float(x[i])
    evidence.update(point=i + 1, value=float(signal[i]))
    if k == "E":
        evidence["potential"] = coordinate
        where = f"原始电位 {coordinate:.8g} V"
    else:
        evidence["time"] = coordinate
        where = f"{coordinate:.8g} s"
    evidence["text"] = (
        f"{desc} · 记录值首次达限 {where}（第 {i + 1} 点） · {source} {signal[i]:.6g} C"
        f"{caveat}；不代表仪器已自动停止。"
    )
    return evidence


def current_ratios(current, *, name=None):
    """BE at one reading per storage interval, as in 21.02 at 0x75AD10.

    Divide the original unprocessed values before converting to display
    units. The initial value is the first complete storage interval.
    """
    data = np.asarray(current, dtype=np.float32)
    if data.ndim != 1 or not len(data) or not np.isfinite(data).all():
        return None
    if be.trial(name):
        return be.ratios(name, data.astype(float))
    if data[0] == 0:
        return None
    with np.errstate(over="ignore"):
        ratios = np.abs((data.astype(np.float64) / float(data[0]) * 100).astype(np.float32))
    return ratios if np.isfinite(ratios).all() else None


def ratio_limit(x, current, threshold, *, name=None):
    """Review an imported main BE block. This never sends an instrument stop."""
    if not np.isfinite(threshold) or not 0 <= threshold <= 100:
        raise ValueError("终止电流比应在 0 至 100% 之间")
    relation = f"|I/I₁| < {threshold:g}%"
    common = dict(test=relation, source="原始电流", unit="%")
    if threshold == 0:
        return dict(**common, text="终止电流比为 0%，不按电流比结束")
    if len(x) != len(current):
        raise ValueError("时间和电流点数不一致")
    ratios = current_ratios(current, name=name)
    if ratios is None:
        reason = "初始电流为零" if len(current) and current[0] == 0 else "电流数据无效"
        return dict(**common, text=reason + "，无法计算电流比")
    hits = np.flatnonzero(ratios < np.float32(threshold))
    if not len(hits):
        return dict(**common, text=f"{relation} · 当前记录未达限，末点 {ratios[-1]:.5g}%")
    i = int(hits[0])
    return dict(
        **common,
        point=i + 1,
        time=float(x[i]),
        value=float(ratios[i]),
        text=f"{relation} · 首次低于设定值 {x[i]:.8g} s（第 {i + 1} 点） · 电流比 {ratios[i]:.5g}%",
    )


def potential_limit(trace, plan):
    """OCPT high and low limits warn. They do not discard later samples."""
    from voltlab.experiments.station import rebase

    if not all(k in plan.get("fields", {}) for k in ("el", "eh")):
        return None
    raw = rebase(plan, "raw")
    low, high = float(raw["el"]), float(raw["eh"])
    _, x, y, _ = trace
    off = np.flatnonzero((y <= low) | (y >= high))
    relation = f"参比电位 ≤ {low:.6g} V 或 ≥ {high:.6g} V"
    common = dict(test=relation, source="原始开路电位", unit="V")
    if not len(off):
        return dict(**common, text=relation + " · 当前记录未达限")
    i = int(off[0])
    edge = "低限" if y[i] <= low else "高限"
    return dict(
        **common,
        point=i + 1,
        time=float(x[i]),
        value=float(y[i]),
        text=f"开路电位首次触及{edge} {x[i]:.7g} s（第 {i + 1} 点） · 原始参比 {y[i]:.7g} V · 仅提醒，保留后续读数",
    )


def check_limit(name, d, plan):
    if not plan or be.before(name):
        return None
    if plan.get("tech") == "ocp" and getattr(name, "technique", None) == "OCPT" and d[0] == "V":
        return potential_limit(d, plan)
    limit = (plan.get("macro") or {}).get("limit")
    value = plan.get("fields", {}).get("charge")
    if value is not None and str(value).strip():
        # A directly entered zero is not a blank/disabled field.
        if isinstance(value, bool):
            raise ValueError("累计电量截止需要有效数字，留空不设限")
        threshold = float(value)
        if not np.isfinite(threshold) or not 0 < threshold <= 100000:
            raise ValueError("累计电量截止需大于 0 且不超过 100000 C，留空不设限")
        limit = {"mode": "charge", "value": threshold}
    elif limit and limit["mode"] == "charge" and "charge" in plan.get("fields", {}):
        return None
    if not limit:
        if plan.get("tech") == "be" and getattr(name, "technique", None) == "BE":
            ratio = plan.get("fields", {}).get("ratio")
            if ratio is not None and str(ratio).strip():
                k, x, y, _ = d
                current = y if k == "t" else (getattr(name, "source", None) or {}).get("原表电流 / A")
                if current is not None and len(current) >= len(x):
                    return ratio_limit(x, current[: len(x)], float(ratio), name=name)
        return None
    mode, threshold = limit["mode"], float(limit["value"])
    if mode not in ("charge", "above", "below"):
        return None
    k, x, y, _ = d
    if mode == "charge":
        return charge_limit(name, d, plan, threshold)
    if k in ("t", "E"):
        signal, source = y, "原始电流"
        unit = "A"
    else:
        return None
    indices = np.flatnonzero(crosses(signal, threshold, mode))
    relation = "≤" if mode == "below" else "≥"
    desc = f"|{'Q' if unit == 'C' else 'I'}| {relation} {threshold:g} {unit}"
    if not len(indices):
        return dict(test=desc, source=source, text=f"{desc} · 当前记录未达限")
    i = int(indices[0])
    if k == "E":
        return dict(
            test=desc,
            source=source,
            point=i + 1,
            potential=float(x[i]),
            value=float(signal[i]),
            unit=unit,
            text=f"{desc} · 首次达限 原始电位 {x[i]:.8g} V（第 {i + 1} 点） · {source} {signal[i]:.6g} {unit}",
        )
    return dict(
        test=desc,
        source=source,
        point=i + 1,
        time=float(x[i]),
        value=float(signal[i]),
        unit=unit,
        text=f"{desc} · 首次达限 {x[i]:.8g} s（第 {i + 1} 点） · {source} {signal[i]:.6g} {unit}",
    )


def differences(name, row):
    from voltlab.experiments.methods import CODES
    from voltlab.experiments.station import rebase

    if not row or "tech" not in row or "fields" not in row:
        return []
    code = CODES.get(row["tech"], row["tech"].upper())
    got = getattr(name, "technique", None)
    if got and got != code:
        return [f"文件方法 {got} 与方案 {code} 不同"]
    data = getattr(name, "metadata", None) or {}
    raw = rebase(row, "raw")
    compared = [
        ("ei", "初始电位", "V", ["起始电位 / V", "Init E (V)"]),
        ("eh", "高限", "V", ["上限电位 / V", "High E (V)"]),
        ("el", "低限", "V", ["下限电位 / V", "Low E (V)"]),
        ("ef", "终止电位", "V", ["终止电位 / V", "Final E (V)"]),
        ("dt", "采样间隔", "s", ["采样间隔 / s", "Sample Interval (s)"]),
        ("qt", "静置时间", "s", ["静置时间 / s", "Quiet Time (sec)"]),
        ("v" if code != "TAFEL" else "slow", "扫速", "mV/s", ["扫速 / mV s⁻¹"]),
        ("cl", "扫描段数", "段", ["扫描段数"]),
    ]
    assumed = (row.get("macro") or {}).get("assumed", [])
    out = []
    for field, title, unit, labels in compared:
        if field not in raw:
            continue
        found = next((data[label] for label in labels if label in data), None)
        if found is None:
            continue
        try:
            a, b = float(found), float(raw[field])
        except (ValueError, TypeError):
            continue
        if not np.isclose(a, b, rtol=1e-6, atol=1e-7):
            which = "预览补值" if field in assumed else "方案"
            out.append(f"{title} · 文件 {a:g} {unit} / {which} {b:g} {unit}")
    return out
