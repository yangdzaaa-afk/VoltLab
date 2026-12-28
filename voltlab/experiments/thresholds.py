"""Review recorded traces against threshold settings, with no device interaction."""

import numpy as np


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
    received = source.get("接收累积电量 / C")
    if received is not None and len(received) >= len(x):
        return received[: len(x)], "接收累积电量"
    printed = source.get("原表电量 / C")
    if printed is not None and len(printed) >= len(x):
        return printed[: len(x)], "原表电量"
    if k != "t" or getattr(name, "technique", None) not in ("i-t", "BE", "CA"):
        return None, None
    if len(x) < 2 or min(np.diff(x)) <= 0:
        return None, None
    # Include the first interval only when the data start at exactly one
    # sample period. Do not assume an origin for an interrupted recording.
    dt = np.diff(x)
    if not np.isclose(x[0], dt[0], rtol=1e-5) or not np.allclose(dt, dt[0], rtol=1e-5):
        return None, None
    return np.cumsum(y) * dt[0], "由原始电流估算"


def check_limit(name, d, plan):
    if not plan:
        return None
    limit = (plan.get("macro") or {}).get("limit")
    value = plan.get("fields", {}).get("charge")
    if str(value or "").strip():
        limit = {"mode": "charge", "value": float(value)}
    elif limit and limit["mode"] == "charge" and "charge" in plan.get("fields", {}):
        return None
    if not limit:
        return None
    mode, threshold = limit["mode"], float(limit["value"])
    if mode not in ("charge", "above", "below"):
        return None
    k, x, y, _ = d
    if mode == "charge":
        signal, source = charge_series(name, d)
        if signal is None:
            return None
        unit = "C"
    elif k in ("t", "E"):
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
