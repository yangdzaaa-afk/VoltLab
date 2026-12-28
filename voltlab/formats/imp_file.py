"""CHI_imp_sim two-terminal circuit interchange. No native structures are loaded."""

import json
import re
import struct
from pathlib import Path

from voltlab.analysis.impedance.layout import pin_groups
from voltlab.analysis.impedance.model import Circuit, ELEMENTS

MAGIC = b"CHI_imp_sim"
KINDS = tuple(ELEMENTS)


def load(path):
    path = Path(path)
    if path.stat().st_size > 128 * 1024:
        raise ValueError("电路文件过大")
    raw = path.read_bytes()
    if path.suffix.lower() == ".imp":
        return unpack(raw)
    value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict) or value.get("format") != "VoltLab.Circuit.1":
        raise ValueError("请选择 VoltLab 电路文件")
    return Circuit(value["model"]).model


def dump(model):
    d = dict(format="VoltLab.Circuit.1", model=Circuit(model).model)
    return json.dumps(d, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")


def unpack(raw):
    if not raw.startswith(MAGIC) or len(raw) < 19:
        raise ValueError("不是 CHI 等效电路文件")
    nw = struct.unpack_from("<i", raw, 11)[0]
    start = 15 + nw * 180
    if not 1 <= nw <= 40 or len(raw) < start + 4:
        raise ValueError("接线表长度错误")
    version, n = divmod(struct.unpack_from("<i", raw, start)[0], 1000)
    size = 276 if version == 1 else 216
    if version not in (0, 1) or not 3 <= n <= 20 or len(raw) != start + 4 + n * size:
        raise ValueError("元件表版本或长度错误")
    # Endpoints use a signed record index. Positive is right, negative is left.
    groups = {pin: {pin} for pin in [1, -2] + [s * i for i in range(3, n + 1) for s in (-1, 1)]}
    adj = {p: set() for p in groups}
    for i in range(nw):
        a, b, count = struct.unpack_from("<3i", raw, 15 + i * 180)
        if a not in groups or b not in groups or abs(a) == abs(b) or not 0 <= count <= 20:
            raise ValueError(f"第 {i + 1} 根连线异常")
        adj[a].add(b)
        adj[b].add(a)
        g = groups[a] | groups[b]
        for pin in g:
            groups[pin] = g
    if -2 in groups[1]:
        raise ValueError("两个总端口被短接")
    ids = {frozenset(groups[1]): 1, frozenset(groups[-2]): 0}

    def node(pin):
        return ids.setdefault(frozenset(groups[pin]), len(ids))

    parts = []
    names = set()
    for i in range(1, n + 1):
        rec = raw[start + 4 + (i - 1) * size : start + 4 + i * size]
        # Require the saved adjacency table and wires to describe the same edges.
        for pin, offset in ((-i, 108 if version else 48), (i, 192 if version else 132)):
            if pin not in adj:
                continue
            count = struct.unpack_from("<i", rec, offset)[0]
            if not 0 <= count <= 19:
                raise ValueError("元件连接数错误")
            links = struct.unpack_from("<" + "i" * count, rec, offset + 8)
            if set(links) != adj[pin] or len(links) != len(set(links)):
                raise ValueError("接线与元件连接表不一致，无法确认拓扑")
        if i < 3:
            continue
        type_id, x, y = struct.unpack_from("<3i", rec, 12)
        if not 1 <= type_id <= len(KINDS) or (not version and type_id > 5):
            raise ValueError("未知元件类型")
        k = KINDS[type_id - 1]
        params = ELEMENTS[k][1]
        m = len(params)
        if version and struct.unpack_from("<i", rec, 24)[0] != m:
            raise ValueError("元件参数个数错误")
        values = list(struct.unpack_from("<" + "f" * m, rec, 28 if version else 24))
        fixed = [bool(t) for t in rec[52 : 52 + m]] if version else [rec[10] == 84] + [True] * (m - 1)
        name = rec[: 11 if version else 10].split(b"\0", 1)[0].decode("gbk", "replace").strip()
        name = re.sub(r"[^\w.·-]", "_", name) or k + str(i - 2)
        while name.casefold() in names:
            name += "_"
        names.add(name.casefold())
        # Legacy inputs are single precision. Include valid legacy values just outside defaults.
        lo = [min(p[3], v) for p, v in zip(params, values)]
        hi = [max(p[4], v) for p, v in zip(params, values)]
        e = dict(name=name, kind=k, a=node(-i), b=node(i), values=values, fixed=fixed, lower=lo, upper=hi)
        if 0 <= x <= 10000 and 0 <= y <= 10000:
            e["pos"] = [x, y]
        parts.append(e)
    return Circuit(dict(law="chi21", elements=parts)).model


def layout(elements):
    # Orient the automatic layout by graph distance from the entry port.
    dist = {1: 0}
    for _ in elements:
        for e in elements:
            for a, b in [(e["a"], e["b"]), (e["b"], e["a"])]:
                if a in dist:
                    dist[b] = min(dist.get(b, 100), dist[a] + 1)
    layers = {}
    for i, e in enumerate(elements, 3):
        layers.setdefault(min(dist[e["a"]], dist[e["b"]]), []).append(i)
    pos = {1: (300, 5000), 2: (9600, 5000)}
    for j, ids in enumerate(layers[k] for k in sorted(layers)):
        for level, i in enumerate(ids):
            pos[i] = tuple(
                elements[i - 3].get("pos")
                or [int(800 + (j + 0.5) * 8000 / len(layers)), int(750 + (level + 0.5) * 8500 / len(ids))]
            )
    return pos


def pack(model):
    els = Circuit(model).parts
    if len(els) > 18:
        raise ValueError("CHI 21.02 电路最多 18 个元件，建议保存为 VoltLab 电路")
    records = {i: bytearray(276) for i in range(1, len(els) + 3)}
    pins = pin_groups(els)
    pos = layout(els)
    for i, rec in records.items():
        struct.pack_into("<ii", rec, 16, *pos[i])
        if i <= 2:
            continue
        e = els[i - 3]
        try:
            b = e["name"].encode("gbk")
        except UnicodeEncodeError:
            raise ValueError("CHI 不支持该元件名，请更名或保存为 VoltLab 电路") from None
        if len(b) > 11:
            raise ValueError("CHI 元件名最多 11 个字节，请缩短或保存为 VoltLab 电路")
        rec[: len(b)] = b
        struct.pack_into("<i", rec, 12, KINDS.index(e["kind"]) + 1)
        struct.pack_into("<i", rec, 24, len(e["values"]))
        struct.pack_into("<i", rec, 48, e["fixed"].count(False))
        for j, (v, fixed) in enumerate(zip(e["values"], e["fixed"])):
            for off in [28, 60, 80]:
                struct.pack_into("<f", rec, off + 4 * j, v)
            rec[52 + j] = int(fixed)
    wires = []

    def xy(pin):
        x, y = pos[abs(pin)]
        return x + (400 if pin > 2 else 0), y

    def connect(pin, other):
        rec = records[abs(pin)]
        offset = 108 if pin < 0 else 192
        n = struct.unpack_from("<i", rec, offset)[0] + 1
        if n > 19:
            raise ValueError("单个端点接线过多")
        struct.pack_into("<i", rec, offset, n)
        struct.pack_into("<i", rec, offset + 4 + 4 * n, other)

    for group in pins.values():
        first = group[0]
        for pin in group[1:]:
            a, b = sorted((first, pin), key=lambda t: xy(t)[0])
            connect(a, b)
            connect(b, a)
            x, y = xy(a)
            u, v = xy(b)
            wire = bytearray(180)
            mx = (x + u) // 2
            struct.pack_into("<iii", wire, 0, a, b, 1 if y == v else 3)
            struct.pack_into("<ii", wire, 12, x, y)
            if y != v:
                struct.pack_into("<iiii", wire, 20, mx, y, mx, v)
            struct.pack_into("<ii", wire, 20 if y == v else 36, u, v)
            struct.pack_into("<ii", wire, 172, u, v)
            wires.append(wire)
    if len(wires) > 40:
        raise ValueError("CHI 21.02 电路最多 40 根线")
    raw = MAGIC + struct.pack("<i", len(wires)) + b"".join(wires)
    raw += struct.pack("<i", 1000 + len(records)) + b"".join(records.values())
    unpack(raw)
    return raw
