"""Recording schema for measured potential and intermittent hold current.

The raw word includes the status byte(s). A commanded current is never
substituted for a measured current. The global order restores the wire stream.
"""

import numpy as np

from voltlab.data import TraceName


def width(program):
    mode = program["mode"]
    return max(2, mode) + (1 + int(mode == 1) if program["method"] == "CP" else 0)


def raw_label(program):
    return f"原码字节 1–{width(program)} / LE"


def columns(program, channel, offset, area):
    result = {
        raw_label(program): 2,
        "接收序号": 3,
        "主机收到时间 / s": 4,
        "ADC 校正电压 / V": 5,
        "累计时间 / s": 6,
        "设定电位 / V" if channel else "设定电流 / mA": 7,
        "量程码": 8,
    }
    if program["method"] == "CP":
        result.update({"恒流段号": 9, "状态字节": 10})
    if program["method"] == "ISTEP":
        result.update({"阶跃序号": 9, "循环序号": 10})
    if area is not None:
        result["方案折算电流密度 / (mA/cm²)" if channel else "设定电流密度 / (mA/cm²)"] = 11
    if offset is not None:
        result["设定电位 / V vs. RHE" if channel else "方案折算电位 / V vs. RHE"] = 12
    return result


def values(program, pt, elapsed, interval, offset, area):
    voltage = pt.setpoint if pt.channel else pt.value
    milliamps = pt.value * 1000 if pt.channel else pt.setpoint
    return (
        pt.index * interval,
        pt.value,
        int.from_bytes(pt.raw, "little"),
        pt.order,
        elapsed,
        pt.adc,
        pt.order * interval,
        pt.setpoint,
        pt.range_code,
        pt.phase,
        pt.raw[0] if program["method"] == "CP" else pt.cycle,
        milliamps / area if area else 0.0,
        voltage + offset if offset is not None else 0.0,
    )


class CurrentData:
    def __init__(self, program, interval, offset, area):
        self.program, self.interval = program, interval
        self.offset, self.area = offset, area
        self.lengths = (program["voltagePoints"],)
        if program["holdPoints"]:
            self.lengths += (program["holdPoints"],)
        self.counts = [0] * len(self.lengths)
        self.rows = [np.empty((n, 13)) for n in self.lengths]
        self.labels = [columns(program, channel, offset, area) for channel in range(len(self.rows))]

    def append(self, pt, elapsed):
        if pt.index != self.counts[pt.channel] + 1 or pt.order != sum(self.counts) + 1:
            raise ValueError("恒流采集序号不连续")
        self.rows[pt.channel][pt.index - 1] = values(
            self.program, pt, elapsed, self.interval, self.offset, self.area
        )
        self.counts[pt.channel] += 1

    def items(self, title, info, status, counts):
        items = []
        for j, n in enumerate(counts):
            label = "保持电流" if j else "恒流电位"
            name = TraceName(f"{title} · {label}")
            name.technique = self.program["method"]
            name.metadata = dict(info, 通道=label, 接收状态=status, 有效点数=n, 计划点数=self.lengths[j])
            if self.program["variable"] and not j:
                name.metadata.update(计划点数=None, 恒流段保护点数=self.lengths[j])
            a = self.rows[j][:n].T.view()
            a.flags.writeable = False
            name.source = {k: a[index] for k, index in self.labels[j].items()}
            items.append((name, ("t" if j else "V", a[0], a[1], None)))
        return items

    def words(self):
        result = [0] * sum(self.counts)
        for a, n in zip(self.rows, self.counts):
            for row in a[:n]:
                result[int(row[3]) - 1] = int(row[2])
        return result

    def matches(self, items):
        if len(items) != len(self.counts):
            return False
        for j, (name, (kind, x, y, _)) in enumerate(items):
            a = self.rows[j][: self.counts[j]].T
            if (
                kind != ("t" if j else "V")
                or not np.array_equal(x, a[0])
                or not np.array_equal(y, a[1])
                or any(not np.array_equal(name.source.get(k), a[i]) for k, i in self.labels[j].items())
            ):
                return False
        return True


def validate_order(items, context, *, complete):
    """Check the chronological merge even for a recovered or cut record."""
    origin = context["origin"]
    if (
        len(items) != 2
        or [d[0] for _, d in items] != ["V", "t"]
        or [n.metadata.get("通道") for n, _ in items] != ["恒流电位", "保持电流"]
        or any(n.metadata.get("原码来源") != origin for n, _ in items)
    ):
        raise ValueError("CP 分时记录与采集通道不符")
    total = sum(len(d[1]) for _, d in items)
    seen = np.zeros(total, dtype=bool)
    for name, (_, x, _, _) in items:
        order = name.source.get("接收序号")
        if (
            order is None
            or len(order) != len(x)
            or (complete and len(x) < (2 if name.metadata["通道"] == "恒流电位" else 1))
            or np.any(np.diff(order) <= 0)
            or np.any(np.diff(x) <= 0)
            or np.any(order != np.floor(order))
            or np.any(order < 1)
            or np.any(order > total)
        ):
            raise ValueError("CP 分时记录的接收序号或时间有误")
        seen[order.astype(np.int64) - 1] = True
    if not np.all(seen):
        raise ValueError("CP 分时记录有遗漏或重复读数")
