"""Live current-program statistics from a single, unprocessed voltage trace."""

import numpy as np


def statistics(items, options, window=None):
    if len(items) != 1:
        return None
    name, (kind, x, y, _) = items[0]
    info = getattr(name, "metadata", None) or {}
    raw = getattr(name, "source", None) or {}
    method = getattr(name, "technique", None)
    if (
        kind != "V"
        or method not in ("CPCR", "ISTEP")
        or "设定电流 / mA" not in raw
        or "电位下限 / V vs. Ref." not in info
        or not len(x)
    ):
        return None
    lo, hi = (
        (0, len(x))
        if window is None
        else (np.searchsorted(x, window[0]), np.searchsorted(x, window[1], side="right"))
    )
    if hi <= lo:
        return None
    applied = raw["设定电流 / mA"]
    dt = info["采样间隔 / s"]
    shift = float(options.get("shift") or 0.0)
    voltage = np.asarray(y) + shift
    lower = info["电位下限 / V vs. Ref."] + shift
    upper = info["电位上限 / V vs. Ref."] + shift
    lines = []
    if method == "ISTEP":
        cycle = raw["循环序号"]
        row = raw["阶跃序号"]
        edges = np.flatnonzero((np.diff(row[lo:hi]) != 0) | (np.diff(cycle[lo:hi]) != 0)) + lo + 1
        starts = np.r_[lo, edges]
        ends = np.r_[edges, hi]
        # Preserve one cycle per row even when only one step is active.
        charges = applied[starts] * (ends - starts) * dt
    else:
        starts, ends = [lo], [hi]
        start = applied[lo - 1] if lo else info["斜坡起点 / mA"]
        charges = [(hi - lo) * dt * (start + applied[hi - 1]) / 2]
    means = np.add.reduceat(voltage[lo:hi], np.asarray(starts) - lo) / (np.asarray(ends) - starts)
    for first, end, avg, q in zip(starts, ends, means, charges, strict=True):
        lines.append(
            dict(
                step=int(row[first]) if method == "ISTEP" else None,
                cycle=int(cycle[first]) if method == "ISTEP" else None,
                n=int(end - first),
                time=float(x[end - 1]),
                ma=float(applied[end - 1]),
                mean=float(avg),
                last=float(voltage[end - 1]),
                charge=float(q),
            )
        )
    trip = info.get("越限读数")
    marker = None
    if trip and (window is None or window[0] <= trip["时间 / s"] <= window[1]):
        marker = dict(
            index=trip["序号"],
            time=trip["时间 / s"],
            value=trip["电位 / V vs. Ref."] + shift,
            side=trip["方向"],
            raw=trip["ADC 原码"],
        )
    near = min(float(voltage[lo:hi].min()) - lower, upper - float(voltage[lo:hi].max()))
    return dict(
        method=method,
        steps=lines,
        n=int(hi - lo),
        segments=len(lines),
        low=lower,
        high=upper,
        margin=near,
        charge=float(np.sum(charges)),
        trip=marker,
        basis="RHE" if options.get("shift") else "参比",
        window=window,
    )
