"""Append-only, calibrated i-t columns for a running WE1 measurement.

The VLT writer consumes only new slices. Snapshot lengths are immutable:
neither a later receive nor a resize can mutate an already published row.
Terminal verification still reconstructs every column from the original
evidence before a record can be published as complete.
"""

import numpy as np

from voltlab.acquisition.decoders.adc import single
from voltlab.data import TraceName

CLOCK = "index-ms-v1"
VENDOR_TIME = "原厂累加时间 / s"
INTEGRAL = "按设定间隔积分电量 / C"


def clocks(name, ms, native, current):
    """Keep the native abscissa and cutoff separate from the full precision timeline."""
    name.metadata["采样间隔 / s"] = ms / 1000
    name.metadata["时间步长 / ms"] = ms
    name.metadata["坐标来源"] = "接收序号乘方案采样间隔，首点为一个间隔。原厂累加时间、主机收到时间另列。"
    name.metadata["电量说明"] += " 另按设定间隔以双精度积分供分析，不参与截止判断。"
    axis = name.source["接收序号"] * ms / 1000
    name.source["仪器采样时间 / s"] = axis
    name.source[VENDOR_TIME] = native
    name.source[INTEGRAL] = np.cumsum(current * (ms / 1000), dtype=np.float64)
    return axis


class TimedColumns:
    def __init__(self, items, spec):
        [(name, (kind, x, _, _))] = items
        if spec.method != "i-t" or spec.mode not in (4, 5) or kind != "t" or len(x):
            raise ValueError("i-t 追加列需要已标定的空通道")
        self.spec = spec
        self.template = name
        self.n = 0
        self.dt = single(spec.interval)
        self.ms = name.metadata.get("时间步长 / ms")
        self.columns = ("x", "y", *name.source)
        self.word = f"原码字节 1–{spec.size} / LE"
        self.area = name.metadata.get("方案面积 / cm²")
        expected = {
            "接收序号",
            "仪器采样时间 / s",
            "主机收到时间 / s",
            "溢出标志",
            "接收累积电量 / C",
            self.word,
            "ADC 校正电压 / V",
        }
        if self.ms:
            expected.update((VENDOR_TIME, INTEGRAL))
        if self.area:
            expected.add("方案折算电流密度 / (mA/cm²)")
        if expected != set(name.source):
            raise ValueError("i-t 实时列与归档列不一致")
        self.data = {key: np.empty(0) for key in self.columns}

    def append(self, samples):
        n = self.n
        end = n + len(samples)
        if end > self.spec.length:
            raise ValueError("i-t 增量超出计划点数")
        if end > len(self.data["x"]):
            capacity = min(self.spec.length, max(end, 1024, 2 * len(self.data["x"])))
            for key, old in self.data.items():
                new = np.empty(capacity)
                new[:n] = old[:n]
                self.data[key] = new
        d = self.data
        pos = float(d[VENDOR_TIME if self.ms else "x"][n - 1]) if n else 0.0
        integral = float(d[INTEGRAL][n - 1]) if self.ms and n else 0.0
        charge = d["接收累积电量 / C"][n - 1] if n else 0.0
        for i, sample in enumerate(samples, n):
            if sample.index != i + 1 or len(sample.raw) != self.spec.size:
                raise ValueError("i-t 追加序号或原码长度不符")
            pos = single(pos + self.dt)
            charge = self.spec.sample(sample.raw, i, charge).charge
            if self.ms:
                integral += sample.value * (self.ms / 1000)
                d[INTEGRAL][i] = integral
                d[VENDOR_TIME][i] = pos
                d["x"][i] = sample.index * self.ms / 1000
            else:
                d["x"][i] = pos
            d["y"][i] = sample.value
            d["接收序号"][i] = sample.index
            d["仪器采样时间 / s"][i] = d["x"][i] if self.ms else sample.index * self.spec.interval
            d["主机收到时间 / s"][i] = sample.arrival
            d["溢出标志"][i] = 0
            d["接收累积电量 / C"][i] = charge
            d[self.word][i] = int.from_bytes(sample.raw, "little")
            d["ADC 校正电压 / V"][i] = sample.voltage
            if self.area:
                d["方案折算电流密度 / (mA/cm²)"][i] = sample.value * 1000 / self.area
        self.n = end
        name = TraceName(str(self.template))
        name.technique = self.template.technique
        name.metadata = dict(self.template.metadata, 有效点数=end, 分时总点数=end, 接收状态="正在接收")
        name.source = {key: d[key][:end] for key in self.template.source}
        return [(name, ("t", d["x"][:end], d["y"][:end], None))]
