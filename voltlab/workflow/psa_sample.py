"""Two PSA channels in acquisition order, retaining exact bytes and separate clocks."""

import numpy as np

from voltlab.data import TraceName, phases

DEPOSIT = "沉积电流"
STRIP = "溶出电位"
ORDER = "接收序号"
RX = "本阶段接收时间 / s"
CLOCK = "沉积读数时刻 / ms"
DENSITY = "方案折算电流密度 / (mA/cm²)"
RHE = "方案折算电位 / V vs. RHE"


def raw_label(width):
    return f"原码字节 1–{width} / LE"


def columns(deposit, size, area, offset):
    names = [ORDER, RX, raw_label(size)]
    if deposit:
        names.extend([CLOCK, "原厂监测电量 / C", "首末点间梯形积分 / C"])
        if area:
            names.append(DENSITY)
    else:
        names.extend(["状态字节", "溶出设定电流 / mA"])
        if offset is not None:
            names.append(RHE)
    return names


def values(pt, elapsed, order, program, area, offset):
    fields = [pt.time, pt.value, order, elapsed, int.from_bytes(pt.raw, "little")]
    if pt.deposition:
        fields.extend([round(pt.time * 1000), pt.native_charge, pt.integral])
        if area:
            fields.append(pt.value * (1000 / area))
    else:
        fields.extend([pt.raw[0], program["requestedMA"]])
        if offset is not None:
            fields.append(pt.value + offset)
    return fields


class StrippingData:
    def __init__(self, program, audit, area):
        self.program, self.area, self.offset = program, area, audit["referenceOffsetV"]
        mode = program["mode"]
        self.width = max(mode, 2) + 1 + int(mode == 1)
        self.lengths = (program["guardPoints"],)
        if program["depositionGuardPoints"]:
            self.lengths = (program["depositionGuardPoints"], *self.lengths)
        self.counts = [0] * len(self.lengths)
        self.labels = [
            columns(
                i < len(self.lengths) - 1,
                4 if i < len(self.lengths) - 1 else self.width,
                area,
                self.offset,
            )
            for i in range(len(self.lengths))
        ]
        self.rows = [
            np.empty((min(n, 256), len(labels) + 2))
            for n, labels in zip(self.lengths, self.labels, strict=True)
        ]

    def append(self, pt, elapsed):
        j = 0 if pt.deposition else len(self.rows) - 1
        n = self.counts[j]
        if (
            n + 1 != pt.index
            or n >= self.lengths[j]
            or pt.deposition
            and (len(self.rows) != 2 or self.counts[1])
            or j
            and not self.counts[0]
        ):
            raise ValueError("PSA 阶段或采样序号不符")
        rows = self.rows[j]
        if n == len(rows):
            bigger = np.empty((min(n * 2, self.lengths[j]), rows.shape[1]))
            bigger[:n] = rows
            self.rows[j] = rows = bigger
        rows[n] = values(pt, elapsed, sum(self.counts) + 1, self.program, self.area, self.offset)
        self.counts[j] += 1

    def items(self, title, info, status, counts):
        result = []
        for j, n in enumerate(counts):
            dep = j + 1 < len(counts)
            label = DEPOSIT if dep else STRIP
            name = TraceName(f"{title} · {label}")
            name.technique = "PSA"
            meta = name.metadata = dict(
                info,
                接收状态=status,
                有效点数=n,
                计划点数=None,
                保护点数=self.lengths[j],
                每点字节数=4 if dep else self.width,
                通道=label,
                结束方式="沉积时间" if dep else "包边界终止标记",
            )
            if dep:
                meta.pop("采样间隔 / s", None)
                meta.pop("采样模式", None)
                meta["累积除数"] = 9999
                meta["灵敏度 / (A/V)"] = self.program["monitorSensitivity"]
                calibration = info.get("沉积标定", {})
                for key, source in (
                    ("ADC 零点 / V", "zero"),
                    ("ADC 增益", "gain"),
                    ("ADC 满标度 / V", "span"),
                ):
                    meta.pop(key, None)
                    if calibration:
                        meta[key] = calibration[source]
            a = self.rows[j][:n].T.view()
            a.flags.writeable = False
            name.source = dict(zip(self.labels[j], a[2:], strict=True))
            result.append((name, ("t" if dep else "V", a[0], a[1], None)))
        return result

    def matches(self, items):
        if len(items) != len(self.rows):
            return False
        for j, (name, (_, x, y, _)) in enumerate(items):
            actual = np.asarray([x, y, *(name.source[k] for k in self.labels[j])]).T
            if not np.array_equal(actual, self.rows[j][: self.counts[j]]):
                return False
        return True

    def words(self):
        return [a[:n, 4].tolist() for a, n in zip(self.rows, self.counts, strict=True)]


def validate(items, *, complete):
    if len(items) not in (1, 2) or not all(phases.sample_stripping(n) for n, _ in items):
        raise ValueError("PSA 样品阶段不完整")
    before = 0
    for j, (name, (kind, x, y, _)) in enumerate(items):
        meta, src = name.metadata, name.source
        dep = j + 1 < len(items)
        size = len(x)
        if (
            kind != ("t" if dep else "V")
            or meta.get("通道") != (DEPOSIT if dep else STRIP)
            or bool(meta["沉积时长 / s"]) != (len(items) == 2)
            or meta["保护点数"] < size
            or len(y) != size
            or not np.array_equal(src[ORDER], before + np.arange(1, size + 1))
            or np.any(np.diff(src[RX]) < 0)
            or np.any(src[RX] < 0)
            or (complete or dep and len(items[-1][1][1]))
            and not size
        ):
            raise ValueError("PSA 采样顺序、长度或阶段异常")
        if dep:
            ms = src[CLOCK]
            if (
                np.any(ms != np.floor(ms))
                or np.any(np.diff(ms) <= 0)
                or not np.array_equal(x, ms / 1000)
                or size
                and (ms[0] < 1 or ms[-1] > round(meta["沉积时长 / s"] * 1000))
            ):
                raise ValueError("沉积阶段时间轴不符")
        else:
            times = (np.arange(1, size + 1) * meta["采样间隔 / s"]).astype(np.float32)
            if not np.array_equal(x, times) or not np.isin(src["状态字节"], (0, 1)).all():
                raise ValueError("溶出阶段时钟或状态字节异常")
        before += size
