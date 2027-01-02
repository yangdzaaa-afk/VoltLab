"""One chronological SSF trace with independently replayable sweep and hold frames."""

from math import isfinite

import numpy as np

from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.decoders.paired_adc import VOLTAGE
from voltlab.data import TraceName


def schedule(scan, program):
    return dict(
        initial=scan.initial,
        quiet=program.get("quietSeconds", 0),
        cycles=1,
        rows=[
            [
                p.number,
                p.interval * p.count,
                p.interval,
                p.programmed,
                p.programmed + p.delta * p.count if p.sweep else None,
            ]
            for p in scan.parts
        ],
    )


class MixedData:
    def __init__(self, scan, audit):
        self.parts = scan.parts
        self.auxiliary = scan.auxiliary
        self.limit = max(p.reads for p in self.parts) * (1 + self.auxiliary)
        self.index = -1
        self.offset = audit["referenceOffsetV"]
        self.area = float(audit["inputPlan"].get("area") or 0)
        self.clock = 0.0
        self.columns = [
            "主机收到时间 / s",
            "溢出标志",
            "程序段号",
            "段内点号",
            "扫描标志",
            "设定电位 / mV",
            "段内时间 / s",
            "原厂扫描坐标 / V",
            "当前点间隔 / ms",
            "ADC 校正电压 / V",
            "阶跃段内累积电量 / C",
            "原码个数",
            "累积除数",
            "设定电位 / V",
            "采样模式",
            "本点字节数",
        ]
        if self.offset is not None:
            self.columns.append("方案折算电位 / V vs. RHE")
        if self.area:
            self.columns.append("方案折算电流密度 / (mA/cm²)")
        if self.auxiliary:
            self.columns.append(VOLTAGE)
        self.columns.extend(f"原码 {i + 1} / uint32 LE" for i in range(self.limit))
        self.rows = np.zeros((scan.timing.count, 2 + len(self.columns)), dtype=float)

    def append(self, spec, index, raw, elapsed):
        frame, j = spec.at(index)
        if j == 0:
            self.index += 1
            self.base = self.clock
            self.axis = self.parts[self.index].start
            self.charge = 0.0
        p = self.parts[self.index]
        point = frame.sample(raw, j + 1, self.charge)
        current = point.values[0]
        self.charge = point.charge or 0.0
        self.clock = self.base + p.interval * (j + 1)
        self.axis = (
            single(self.axis + single(p.delta)) if p.sweep else single((j + 1) * single(p.interval))
        )
        level = p.programmed + (j + 1) * p.delta
        width = frame.widths[0]
        row = self.rows[index]
        words = len(frame.widths)
        row[: len(row) - self.limit + words] = (
            self.clock,
            current,
            elapsed,
            int(point.overflow),
            p.number,
            j + 1,
            int(p.sweep),
            level * 1000,
            (j + 1) * p.interval if p.sweep else self.axis,
            self.axis if p.sweep else 0.0,
            p.interval * 1000,
            point.volts[0],
            self.charge,
            words,
            p.divisor,
            level,
            p.mode,
            len(raw),
            *((level + self.offset,) if self.offset is not None else ()),
            *((current * 1000 / self.area,) if self.area else ()),
            *point.auxiliary,
            *(int.from_bytes(raw[k : k + width], "little") for k in range(0, len(raw), width)),
        )

    def items(self, title, info, status, count):
        data = self.rows[:count].T.view()
        data.flags.writeable = False
        name = TraceName(title)
        name.technique = "SSF"
        name.metadata = dict(info, 接收状态=status, 有效点数=count)
        name.source = dict(zip(self.columns, data[2:], strict=True))
        return [(name, ("t", data[0], data[1], None))]

    def matches(self, items, count):
        if len(items) != 1:
            return False
        name, (kind, x, y, freq) = items[0]
        data = self.rows[:count].T
        return (
            kind == "t"
            and freq is None
            and name.technique == "SSF"
            and np.array_equal(x, data[0])
            and np.array_equal(y, data[1])
            and all(
                np.array_equal(name.source.get(k), v) for k, v in zip(self.columns, data[2:], strict=True)
            )
        )

    def words(self, count):
        return [raw.hex() for raw in frames(self.items("", {}, "", count)[0][0], count)]


def frames(name, count):
    """Rebuild little-endian frame bytes. Zero-filled storage is not a conversion."""
    source = name.source
    auxiliary = VOLTAGE in source
    maximum = 100 if auxiliary else 50
    columns = [
        source[f"原码 {j + 1} / uint32 LE"]
        for j in range(maximum)
        if f"原码 {j + 1} / uint32 LE" in source
    ]
    for i in range(count):
        n, size = source["原码个数"][i], source["本点字节数"][i]
        if not (
            1 <= n <= len(columns)
            and n == int(n)
            and 2 <= size <= 4 * maximum
            and (not auxiliary or (size == 4 * n and n % 2 == 0))
            and size == int(size)
            and size % n == 0
        ):
            raise ValueError("SSF 点内原码字长无效")
        width = int(size / n)
        if width not in (2, 3, 4) or width == 3 and n != 1:
            raise ValueError("SSF 转换字宽无效")
        raw = bytearray()
        for values in columns[: int(n)]:
            v = values[i]
            if not 0 <= v < 1 << (8 * width) or v != int(v):
                raise ValueError("SSF 原码不是有效的无符号整数")
            raw.extend(int(v).to_bytes(width, "little"))
        yield bytes(raw)


def verify(scan, spec, items, audit, program, series, stopped):
    from voltlab.experiments.sample_ssf import check_frame

    name, (_, x, _, _) = items[0]
    size = len(x)
    if (size == spec.length) == stopped or name.metadata.get("分段时序") != schedule(scan, program):
        raise ValueError("SSF 分段时序与记录状态不一致")
    if scan.auxiliary != (VOLTAGE in name.source):
        raise ValueError("SSF 辅助电压列与原始方案不符")
    data = MixedData(scan, audit)
    last = 0.0
    for i, raw in enumerate(frames(name, size)):
        elapsed = name.source["主机收到时间 / s"][i]
        frame, _ = spec.at(i)
        if len(raw) != frame.size or not isfinite(elapsed) or elapsed < last:
            raise ValueError("SSF 帧宽或接收时间异常")
        check_frame(frame, raw, 0, program["sampleEnvelope"]["maxCurrentA"])
        data.append(spec, i, raw, elapsed)
        last = elapsed
    expected = spec.at(size if stopped else size - 1)[0]
    if (
        series.get("ssf_frame_bytes") != expected.size
        or series.get("ssf_word_bytes") != expected.widths[0]
        or series.get("ssf_inputs", 1) != 1 + expected.dual
        or not data.matches(items, size)
    ):
        raise ValueError("SSF 采样原码、阶段或电量复算不一致")
