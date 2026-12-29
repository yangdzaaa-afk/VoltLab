"""Columns retained by a grouped BE trial. Never fill a missing current ratio."""

import numpy as np


def trial(name):
    return getattr(name, "technique", None) == "BE" and bool(
        (getattr(name, "metadata", None) or {}).get("电解阶段")
    )


def before(name):
    return trial(name) and name.metadata["电解阶段"] == "预电解"


def ratios(name, current):
    if not trial(name):
        return None
    n = len(current)
    if not n:
        return None
    first = name.source["首组电流和 / A"][0]
    if first == 0:
        return None
    return np.abs((current / (first / name.metadata["每组读数"]) * 100).astype("f4"))


def _same(a, b):
    return np.array_equal(a, b)


def valid(name, kind, x, y):
    meta = name.metadata
    src = name.source
    n = len(x)
    pre = before(name)
    prior = meta["预电解点数"]
    size = meta["每组读数"]
    dt = meta["原始间隔 / s"]
    step = meta["记录间隔 / s"]
    width = meta["采样模式"]
    div = meta["累积除数"]
    if (
        kind != "t"
        or meta.get("电解阶段") not in ("预电解", "正式电解")
        or type(prior) is not int
        or prior < 0
        or type(size) is not int
        or size not in range(1, 11)
        or width not in (3, 4, 5)
        or type(div) is not int
        or not 1 <= div <= 16777216
        or dt <= 0
        or float(np.float32(dt * size)) != step
        or (pre and (prior != meta["计划点数"] or size != 1 or dt != float(np.float32(0.1))))
    ):
        return False
    cursor = 0 if pre else prior
    delay = float(np.float32(cursor * float(np.float32(0.1))))
    order = np.arange(1, n + 1, dtype=float)
    q = src["接收累积电量 / C"]
    if not (
        _same(src["接收序号"], cursor + order)
        and _same(x, (order * step).astype("f4"))
        and meta["阶段起点 / s"] == delay
        and _same(src["累计时间 / s"], delay + x)
    ):
        return False
    if cursor:
        bg = src["残余电流 / A"]
        count = src["背景取点数"]
        if (
            n
            and (
                not np.all(bg == bg[0])
                or not np.all(count == count[0])
                or not 1 <= count[0] <= prior
                or count[0] != int(count[0])
            )
        ) or not (_same(src["扣除电量 / C"], bg * x) and _same(src["净电量 / C"], q - bg * x)):
            return False
    elif any(k in src for k in ("残余电流 / A", "扣除电量 / C", "净电量 / C", "背景取点数")):
        return False
    # Independent check from integer ADC words. Original readings are stored
    # in acquisition order, so previous group's last charge seeds the next.
    if not n:
        return True
    total = np.zeros(n)
    charge = np.r_[0.0, q[:-1]]
    for i in range(1, size + 1):
        raw = src[f"累积原码 {i}"]
        code = src[f"量程码 {i}"]
        if (
            np.any(raw < 0)
            or np.any(raw >= 1 << (8 * width))
            or np.any(raw != np.floor(raw))
            or np.any(code < 0)
            or np.any(code > 12)
            or np.any(code != np.floor(code))
        ):
            return False
        # 0x7C9D00 stores the low four bytes as a float before adding
        # the high byte. Direct rounding of the 40-bit integer loses ties.
        if width == 5:
            high = np.floor(raw / (1 << 32)) * (1 << 32)
            raw = high + (raw - high).astype("f4")
        v = ((raw.astype("f4").astype(float) / div - 32768) * 10 / 32768).astype("f4").astype(float)
        current = (v * (10.0**-code).astype("f4")).astype("f4").astype(float)
        charge = (charge + current * dt).astype("f4").astype(float)
        total = (total + current).astype("f4").astype(float)
    return (
        _same(q, charge)
        and _same(y, (total / size).astype("f4"))
        and np.all(src["首组电流和 / A"] == total[0])
    )
