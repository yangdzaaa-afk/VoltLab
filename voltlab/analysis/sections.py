"""Shared scan ownership for CV drawing and CHI peak detection."""

import numpy as np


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


def cv_cycle(name, x, cycle):
    """Return the plotted span and the original, nonoverlapping legs of one cycle."""
    if getattr(name, "technique", None) not in (None, "CV"):
        raise ValueError("圈号只适用于循环伏安数据")
    try:
        n = int(str(cycle).strip())
    except (TypeError, ValueError):
        raise ValueError("CV 圈号应为正整数") from None
    if n < 1:
        raise ValueError("CV 圈号应为正整数")
    legs = peak_sections(name, x)
    first = (n - 1) * 2
    selected = legs[first : first + 2]
    if not selected:
        raise ValueError(f"{name} · 圈号超出范围，当前只有 {(len(legs) + 1) // 2} 圈")
    start, end = selected[0].start, selected[-1].stop
    if end - start < 2:
        raise ValueError(f"{name} · 选中圈的数据不足")
    # A true vertex extends the drawing to its endpoint, but still belongs
    # to the next leg for the detector. Never borrow a duplicate midpoint.
    if end < len(x) and np.isclose(x[end] - x[end - 1], x[end - 1] - x[end - 2], rtol=5e-4, atol=2e-7):
        end += 1
    return slice(start, end), [
        (first + index, slice(leg.start - start, leg.stop - start))
        for index, leg in enumerate(selected, 1)
    ]
