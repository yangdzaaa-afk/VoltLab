"""Suggest a geometric CV sampling window, not a non-Faradaic diagnosis."""

import numpy as np


def branch_windows(x):
    """Open intervals traversed exactly once in each direction.

    Use monotonic runs rather than every sample. Repeated potentials between
    steps do not create spurious direction changes or divide by zero.
    """
    x = np.asarray(x, dtype=float)
    if len(x) < 3 or not np.isfinite(x).all():
        return []
    delta = np.diff(x)
    active = np.flatnonzero(delta)
    if not len(active):
        return []
    direction = np.sign(delta[active])
    cuts = np.r_[0, np.flatnonzero(direction[:-1] != direction[1:]) + 1, len(active)]
    events = {}
    for start, end in zip(cuts[:-1], cuts[1:], strict=True):
        a, b = x[active[start]], x[active[end - 1] + 1]
        lo, hi = sorted((float(a), float(b)))
        axis = 0 if a < b else 1
        events.setdefault(lo, [0, 0])[axis] += 1
        events.setdefault(hi, [0, 0])[axis] -= 1
    counts = np.zeros(2, dtype=int)
    previous = None
    windows = []
    for potential, event in sorted(events.items()):
        if previous is not None and tuple(counts) == (1, 1):
            windows.append((previous, potential))
        counts += event
        previous = potential
    return windows


def intersection(left, right):
    """Intersect two ordered lists of disjoint open intervals."""
    i = j = 0
    result = []
    while i < len(left) and j < len(right):
        a, b = left[i]
        c, d = right[j]
        lo, hi = max(a, c), min(b, d)
        if lo < hi:
            result.append((lo, hi))
        if b <= d:
            i += 1
        if d <= b:
            j += 1
    return result


def two_hits(x, target):
    # Exactly the crossing convention used by the Cdl extraction in core.py.
    hits = np.flatnonzero((x[:-1] > target) != (x[1:] > target))
    return len(hits) == 2 and np.prod(np.sign(np.diff(x)[hits])) == -1


def candidate(traces):
    """Widest shared open interval midpoint, independent of current or fit R²."""
    common = None
    for x in traces:
        windows = branch_windows(x)
        common = windows if common is None else intersection(common, windows)
        if not common:
            break
    for lo, hi in sorted(common or [], key=lambda interval: interval[1] - interval[0], reverse=True):
        target = lo + (hi - lo) / 2
        # Prefer a concise round-trip decimal for display and input, but
        # never round a narrow overlap outside its open interval.
        rounded = float(f"{target:.12g}")
        for value in (rounded, target):
            if lo < value < hi and all(two_hits(x, value) for x in traces):
                return dict(low=lo, high=hi, target=value)
    raise ValueError("没有共同的双扫描支取点区间，请检查扫描范围或明确选择单圈")
