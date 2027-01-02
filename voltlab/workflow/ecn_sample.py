"""Synchronous ECN channels. Keep one raw word per ADC, never a 10-byte float."""

import numpy as np

from voltlab.acquisition.decoders.adc import single
from voltlab.data import TraceName, noise

from .storage import long_rows


class NoiseData:
    def __init__(self, program, area):
        self.p = program
        self.signals = program["noiseSignal"]
        self.channels = len(self.signals)
        self.area = area if "I" in self.signals else None
        self.columns = ["主机收到时间 / s", "原厂累计时间 / s", "溢出标志"]
        for i in range(self.channels):
            self.columns.extend((f"原码字节 {i * 5 + 1}–{i * 5 + 5} / LE", f"ADC {i + 1} 校正电压 / V"))
        if "I" in self.signals:
            self.columns.extend(("方向设置前电流 / A", "原厂累计电量 / C"))
        if self.area:
            self.columns.append("方案折算电流密度 / (mA/cm²)")
        self.columns = tuple(self.columns)
        self.growth = long_rows.Growth()
        self.data = np.empty((min(256, program["points"]), 1 + self.channels + len(self.columns)))
        self.clock = self.charge = 0.0

    def append(self, spec, index, raw, elapsed):
        if index == len(self.data) and index < self.p["points"]:
            self.data = self.growth.extend(self.data, self.p["points"])
        point = spec.sample(raw, index + 1, self.charge)
        self.charge = point.charge or 0.0
        self.clock = single(self.clock + spec.interval)
        v = [(index + 1) * self.p["interval"], *point.values, elapsed, self.clock, int(point.overflow)]
        for i in range(self.channels):
            v.extend((int.from_bytes(raw[i * 5 : i * 5 + 5], "little"), point.volts[i]))
        if spec.current:
            v.extend((point.auxiliary[0], point.charge))
        if self.area:
            v.append(1000 * point.values[0] / self.area)
        self.data[index] = v

    def items(self, title, info, status, count):
        block = self.data[:count].T.view()
        block.flags.writeable = False
        src = dict(zip(self.columns, block[self.channels + 1 :], strict=True))
        time = block[0]  # Share the same clock view, including for paired snapshots.
        out = []
        for j, ch in enumerate(self.signals):
            label = "电流噪声" if ch == "I" else "电压噪声"
            name = TraceName(title + " · " + label)
            name.technique = "ECN"
            name.metadata = dict(info, 通道=label, 接收状态=status, 有效点数=count)
            name.source = src.copy()
            out.append((name, ("t" if ch == "I" else "U", time, block[1 + j], None)))
        return noise.pair(out)

    def words(self, count):
        k = 1 + self.channels + 3
        return [
            b"".join(int(row[k + 2 * j]).to_bytes(5, "little") for j in range(self.channels)).hex()
            for row in self.data[:count]
        ]

    def matches(self, items, count):
        if len(items) != self.channels:
            return False
        for (m, (kind, x, y, f)), (n, (k, t, v, _)) in zip(
            items, self.items("", {}, "", count), strict=True
        ):
            if (
                kind != k
                or f is not None
                or m.technique != "ECN"
                or m.metadata.get("通道") != n.metadata["通道"]
                or m.metadata.get("ECN 同步") != n.metadata.get("ECN 同步")
                or not long_rows.equal(t, x)
                or not long_rows.equal(v, y)
                or not all(
                    long_rows.equal(m.source.get(key, ()), values) for key, values in n.source.items()
                )
            ):
                return False
        return True
