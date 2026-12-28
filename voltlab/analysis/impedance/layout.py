"""Place two-terminal circuits on the 10000-unit IMP canvas, without changing the model."""

from collections import defaultdict

from voltlab.analysis.impedance.model import integer

X_BOUNDS = (1000, 8500)
Y_BOUNDS = (1000, 9500)
MOVE = {"left": (-1000, 0), "right": (1000, 0), "up": (0, -1000), "down": (0, 1000)}


def pin_groups(elements):
    """Use the same per-node pin order as the IMP writer (negative left, positive right)."""
    pins = {1: [1], 0: [-2]}
    for i, e in enumerate(elements, 3):
        pins.setdefault(e["a"], []).append(-i)
        pins.setdefault(e["b"], []).append(i)
    return pins


def _wiring(elements):
    links = defaultdict(list)
    for first, *others in pin_groups(elements).values():
        for pin in others:
            links[first].append(pin)
            links[pin].append(first)
    return links


def _columns(ids, links):
    """Follow right-to-left wires starting from the source, then fill parallel branches."""
    columns = defaultdict(int)
    pending = [(abs(p), 1) for p in links[1]]
    while pending:
        while pending:
            i, depth = pending.pop()
            if columns[i]:
                continue
            columns[i] = depth
            for pin in links[i]:
                child = -pin
                if (
                    child > 2
                    and child != i
                    and not columns[child]
                    and all(k != child for k, _ in pending)
                ):
                    pending.append((child, depth + 1))
        for i in ids:
            if not columns[i]:
                same_layer = next((columns[-p] for p in links[-i] if p < -2 and columns[-p]), 0)
                if same_layer:
                    pending.append((i, same_layer))
                    break
    # Limit a column to the furthest attached predecessor plus one step.
    initial = columns.copy()
    for i in ids:
        prev = max([0] + [initial[abs(pin)] - int(pin < 0) for pin in links[-i] if abs(pin) > 2])
        if prev > 0:
            columns[i] = min(columns[i], prev + 1)
    return columns


def _rotate(items, mode):
    return items[mode - 1 :] + items[: mode - 1] if len(items) >= mode else items[::-1]


def _rows(ids, links, columns, mode):
    """Anchor the busiest column, follow its branches and resolve collisions in file order."""
    groups = defaultdict(list)
    for i in ids:
        if columns[i]:
            groups[columns[i]].append(i)
    if not groups:
        return {}
    anchor = max(sorted(groups), key=lambda c: len(groups[c]))
    seed = groups[anchor]
    n = len(seed)
    if mode <= n:
        order = _rotate(seed, mode)
        stack = list(enumerate(order, 1))
    else:
        stack = list(zip(range(n, 0, -1), seed))
    rows = defaultdict(int, {i: r for r, i in stack})
    for r, i in reversed(stack):
        outgoing = links[i]
        if mode <= n:
            outgoing = outgoing[mode - 1 :] + outgoing[: mode - 1]
        elif mode != 4:
            outgoing = outgoing[::-1]
        for pin in outgoing:
            if pin < -2 and not rows[-pin]:
                rows[-pin] = r
                r = r % n + 1
    for _ in ids:
        unassigned = [i for i in ids if not rows[i]]
        for i in unassigned:
            # Follow right first, then left. Direct continuity stays on the same row.
            for sign in (1, -1):
                for pin in _rotate(links[i * sign], mode):
                    if rows[abs(pin)]:
                        rows[i] = rows[abs(pin)] + int(pin * sign > 0)
        if not unassigned or all(not rows[i] for i in unassigned):
            break
    for i in ids:
        occupied = {rows[j] for j in ids if j < i and columns[j] == columns[i]}
        while rows[i] in occupied:
            rows[i] += 1
    return rows


def _center_chain(points, links, start):
    source = start
    seen = set()
    while source not in seen and len(links[source]) == 1:
        seen.add(source)
        end = links[source][0]
        if abs(end) < 3 or source * end >= 0 or links[end] != [source]:
            break
        points[abs(end)][1] = 5000
        source = -end


def _place(ids, links, cols, rows, mode):
    nx = max(cols[i] for i in ids)
    ny = max(rows[i] for i in ids)
    dx = min(2000, max(720, 8500 // (nx + 1)))
    dy = min(2500, max(600, 8500 // ny))
    centered = mode != 4 and dy > 1000
    shift_from = None
    points = {}
    for i in ids:
        x = 5000 - (dx * nx) // 2 + dx * (cols[i] - 1)
        y = 5000 - (dy * (ny + int(centered))) // 2 + dy * rows[i]
        if centered:
            if rows[i] == cols[i] == 1:
                y = 5000
            elif abs(y - 5000) <= 400 and shift_from is None:
                shift_from = cols[i], rows[i]
        points[i] = [x, y]
    if shift_from and shift_from[0] > 1:
        for i in ids:
            if cols[i] >= shift_from[0]:
                points[i][1] += (dy // 2) * (1 if rows[i] > shift_from[1] else -1)
    _center_chain(points, links, 1)
    if mode in (1, 3):
        _center_chain(points, links, -2)
    return [points[i] for i in ids]


def ranked(elements, mode):
    mode = integer(mode, "排列模式", 1, 4)
    if not 1 <= len(elements) <= 24:
        raise ValueError("请选择 1–24 个元件")
    ids = range(3, 3 + len(elements))
    links = _wiring(elements)
    cols = _columns(ids, links)
    rows = _rows(ids, links, cols, mode)
    if not rows or not any(cols.values()) or not any(rows.values()):
        return None
    return _place(ids, links, cols, rows, mode)


def _clamp(value, bounds):
    return max(bounds[0], min(bounds[1], value))


def move(points, direction):
    """Translate all elements by one 21.02 step or roll back as a group at an edge."""
    if direction not in MOVE:
        raise ValueError("移动方向无效")
    dx, dy = MOVE[direction]
    original = [[_clamp(x, X_BOUNDS), _clamp(y, Y_BOUNDS)] for x, y in points]
    candidate = [[x + dx, y + dy] for x, y in original]
    if any(
        not (X_BOUNDS[0] <= x <= X_BOUNDS[1] and Y_BOUNDS[0] <= y <= Y_BOUNDS[1]) for x, y in candidate
    ):
        return original, False
    return candidate, True


def _canvas(points):
    """Keep lengthy or outlying networks on the canvas. Preserve order and distinct positions."""
    out = [list(pair) for pair in points]
    for axis, bounds in enumerate((X_BOUNDS, Y_BOUNDS)):
        start, end = bounds
        values = sorted({p[axis] for p in points})
        if values[0] >= start and values[-1] <= end:
            continue
        if len(values) == 1:
            placed = {values[0]: 5000}
        else:
            placed = {
                value: start + round((end - start) * i / (len(values) - 1))
                for i, value in enumerate(values)
            }
        for p in out:
            p[axis] = placed[p[axis]]
    return out


def position(model, mode=None, direction=None):
    from voltlab.analysis.impedance.model import normalize

    parts = normalize(model)["elements"]
    if direction is not None:
        if any("pos" not in p for p in parts):
            raise ValueError("请先取得所有元件的位置")
        old = [p["pos"] for p in parts]
        points, moved = move(old, direction)
        return {"positions": points, "moved": moved, "adapted": False}
    points = ranked(parts, mode)
    if not points:
        raise ValueError("连线未形成可排列的电路，请先检查两个总端口")
    shown = _canvas(points)
    return {"positions": shown, "moved": True, "adapted": shown != points}
