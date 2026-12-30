"""Append-only, calibrated i-t and scan columns for a running WE1 measurement.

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


class _Columns:
    def reserve(self, samples):
        n = self.n
        end = n + len(samples)
        if end > self.spec.length:
            raise ValueError("接收增量超出计划点数")
        if end > len(self.data["x"]):
            capacity = min(self.spec.length, max(end, 1024, 2 * len(self.data["x"])))
            for key, old in self.data.items():
                new = np.empty(capacity)
                new[:n] = old[:n]
                self.data[key] = new
        return n, end

    def publish(self, end, kind):
        d = self.data
        self.n = end
        name = TraceName(str(self.template))
        name.technique = self.template.technique
        name.metadata = dict(self.template.metadata, 有效点数=end, 分时总点数=end, 接收状态="正在接收")
        name.source = {key: d[key][:end] for key in self.template.source}
        return [(name, (kind, d["x"][:end], d["y"][:end], None))]


class TimedColumns(_Columns):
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
        n, end = self.reserve(samples)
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
        return self.publish(end, "t")


# Only compact terminal records. Incomplete and older captures may carry
# partial words, unverified data or fields that aren't in the numeric columns.
COMPACT_AT = 32_768
_STORAGE = "it-columns-le-v1"


def storage_meta(rows):
    """Reference existing lossless VLT columns without changing the live trace."""
    if len(rows) != 1 or rows[0][5] != "i-t":
        return rows
    row = rows[0]
    meta = row[6]
    trace = meta.get("WE1 原始记录", {})
    if trace.get("time_axis") != CLOCK or not meta.get("原始 JSON SHA-256"):
        return rows
    series = trace["series"]
    readings = series["readings"]
    n = len(readings)
    width = meta["每点字节数"]
    if n < COMPACT_AT or width not in (4, 5) or n != series["received"]:
        return rows
    fields = {"index", "raw_hex", "elapsed_s", "value"}
    if any(point.keys() != fields for point in readings):
        return rows
    marker = dict(storage=_STORAGE, count=n, width=width)
    data = dict(trace, series=dict(series, readings=marker))
    return [(*row[:6], {**meta, "WE1 原始记录": data}, *row[7:])]


def restore_trace(name, y):
    """Rebuild original USB words. The caller verifies the original digest and calibration."""
    meta = name.metadata
    trace = meta.get("WE1 原始记录")
    if not isinstance(trace, dict) or not isinstance(trace.get("series"), dict):
        return trace
    series = trace["series"]
    marker = series.get("readings")
    if not isinstance(marker, dict):
        return trace
    width = marker.get("width")
    n = len(y)
    if (
        trace.get("time_axis") != CLOCK
        or name.technique != "i-t"
        or type(width) is not int
        or width not in (4, 5)
        or type(marker.get("count")) is not int
        or marker != dict(storage=_STORAGE, count=n, width=width)
        or meta.get("每点字节数") != width
        or series.get("received") != n
    ):
        raise ValueError("i-t 原码索引、字宽或点数不符")
    codes = name.source.get(f"原码字节 1–{width} / LE")
    times = name.source.get("主机收到时间 / s")
    if (
        codes is None
        or times is None
        or len(codes) != n
        or len(times) != n
        or not np.array_equal(name.source.get("接收序号"), np.arange(1, n + 1))
        or not np.all(np.isfinite(times))
        or not np.all(np.isfinite(y))
        or not np.all((codes >= 0) & (codes < 1 << (8 * width)) & (codes == np.floor(codes)))
    ):
        raise ValueError("i-t 原码或时间列损坏")
    readings = [
        dict(
            index=i, elapsed_s=float(t), raw_hex=int(code).to_bytes(width, "little").hex(), value=float(v)
        )
        for i, (t, code, v) in enumerate(zip(times, codes, y, strict=True), 1)
    ]
    return dict(trace, series=dict(series, readings=readings))


class ScanColumns(_Columns):
    """Only decode appended scan windows. Retain separate LE words and the final actual range."""

    def __init__(self, items, spec, plan):
        [(name, (kind, x, _, _))] = items
        if spec.method not in ("CV", "LSV") or kind != "E" or len(x):
            raise ValueError("扫描追加列需要已标定的空通道")
        self.n = 0
        self.template = name
        self.spec = spec
        self.plan = plan
        self.axis = plan.coordinates(spec)
        self.area = name.metadata.get("方案面积 / cm²")
        self.width = width = spec.size // spec.reads
        self.codes = [(a, f"原码字节 {a + 1}–{a + width} / LE") for a in range(0, spec.size, width)]
        expected = {
            "接收序号",
            "仪器采样时间 / s",
            "主机收到时间 / s",
            "溢出标志",
            "扫描段号",
            "ADC 校正电压 / V",
        }
        expected.update(k for _, k in self.codes)
        if spec.mode == 14:
            expected.update(("量程码", "实际灵敏度 / (A/V)"))
        if spec.mode == 14 or spec.reads > 1:
            expected.add("接收累积电量 / C")
        if self.area:
            expected.add("方案折算电流密度 / (mA/cm²)")
            if name.metadata["输入方案标度审核（非样品校正）"].get("sourcePotentialBasis") == "rhe":
                expected.add("方案折算电位 / V vs. RHE")
        if expected != set(name.source) or width not in (3, 4, 5):
            raise ValueError("扫描实时列与归档列不一致")
        self.data = {key: np.empty(0) for key in ("x", "y", *name.source)}

    def append(self, samples):
        n, end = self.reserve(samples)
        d = self.data
        cumulative = d.get("接收累积电量 / C")
        charge = float(cumulative[n - 1]) if n and cumulative is not None else 0.0
        for i, sample in enumerate(samples, n):
            if sample.index != i + 1 or len(sample.raw) != self.spec.size:
                raise ValueError("扫描追加序号或原码长度不符")
            d["x"][i] = next(self.axis)
            d["y"][i] = sample.value
            d["接收序号"][i] = sample.index
            d["仪器采样时间 / s"][i] = sample.index * self.spec.interval
            d["主机收到时间 / s"][i] = sample.arrival
            d["溢出标志"][i] = 0
            d["扫描段号"][i] = self.plan.segment(i)
            d["ADC 校正电压 / V"][i] = sample.voltage
            for a, key in self.codes:
                d[key][i] = int.from_bytes(sample.raw[a : a + self.width], "little")
            if cumulative is not None:
                decoded = self.spec.sample(sample.raw, i, charge)
                charge = cumulative[i] = decoded.charge
                if self.spec.mode == 14:
                    d["量程码"][i] = sample.raw[-3]
                    d["实际灵敏度 / (A/V)"][i] = decoded.sensitivity
            if self.area:
                d["方案折算电流密度 / (mA/cm²)"][i] = sample.value * 1000 / self.area
                if "方案折算电位 / V vs. RHE" in d:
                    shift = self.template.metadata["输入方案标度审核（非样品校正）"]["referenceOffsetV"]
                    d["方案折算电位 / V vs. RHE"][i] = d["x"][i] + shift
        return self.publish(end, "E")
