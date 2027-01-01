"""Store the independent readings that form one pulse point, without rounding raw words."""

import numpy as np

from voltlab.acquisition.checks import spectral
from voltlab.acquisition.decoders.fft_adc import SPECTRAL_FIELDS
from voltlab.acquisition.decoders.pulse_adc import GROUPS, TIMED, WIDTH
from voltlab.data import TraceName

from .storage.window_frames import Buffer, Frames


def group_labels(method, kind):
    if (method, kind) in (("IMPE", "ZE"), ("IMPT", "ZT")):
        return spectral.LABELS
    if (method, kind) in (("SWV", "E"), ("DPA", "t"), ("DDPA", "t"), ("ACV", "E"), ("SHACV", "E")):
        return GROUPS[method]
    return ()


class Components:
    def __init__(self, plan, arrival):
        self.method = plan.method
        self.kind = "t" if plan.method in TIMED else "E"
        self.widths = WIDTH[plan.method][plan.timing.mode]
        self.size = sum(self.widths)
        self.labels = GROUPS.get(plan.method, ("",))
        self.n = len(self.labels)
        self.parts = []
        at = 0
        for width in self.widths:
            if width > 5:
                raise ValueError("原码分量不能无损保存")
            self.parts.append((at, at + width))
            at += width
        self.names = (
            [arrival, "溢出标志"]
            + [f"原码字节 {a + 1}–{b} / LE" for a, b in self.parts]
            + [f"换算电压 {j + 1} / V" for j in range(len(self.parts))]
        )
        if self.method == "HMV":
            self.names[-3:] = ["第一半周期 / V", "第二半周期 / V", "状态字节"]
        if self.method == "IPAD":
            self.names[-3:] = [
                "积分平均电压 / V",
                "过载检测最高电压 / V",
                "过载检测最低电压 / V",
                "整周期折算电量 / C",
            ]
        if self.method in ("ACV", "SHACV"):
            self.names[-6:] = [f"相位组 {i + 1} 电压 / V" for i in range(4)] + [
                "辅助电压 1 / V",
                "辅助电压 2 / V",
            ]
        self.values = np.empty((plan.count, 1 + self.n + len(self.names)), dtype=float)

    def append(self, index, x, point, raw, elapsed):
        if (
            len(raw) != self.size
            or len(point.values) != self.n
            or len(point.components) != len(self.parts)
        ):
            raise ValueError("接收的脉冲分量与计划不一致")
        self.values[index] = (
            x,
            *point.values,
            elapsed,
            int(bool(point.overflow)),
            *(int.from_bytes(raw[a:b], "little") for a, b in self.parts),
            *point.components,
            *((point.charge,) if self.method == "IPAD" else ()),
        )

    def items(self, title, count, meta):
        view = self.values[:count].T.view()
        view.flags.writeable = False
        cols = dict(zip(self.names, view[1 + self.n :], strict=True))
        items = []
        for j, label in enumerate(self.labels, 1):
            name = TraceName(title + (" · " + label if label else ""))
            name.technique = self.method
            name.scan = None
            name.metadata = dict(meta)
            if label:
                name.metadata["通道"] = label
            name.source = dict(cols)
            items.append((name, (self.kind, view[0], view[j], None)))
        return items


class SpectralComponents(Components):
    """Each plotted point has two ADC windows and the preceding range check."""

    def __init__(self, plan, arrival):
        self.method = plan.method
        self.kind = "ZE" if self.method == "IMPE" else "ZT"
        self.size = plan.receiver.size
        self.labels = spectral.LABELS
        self.n = len(self.labels)
        self.timed = isinstance(plan, spectral.Timed)
        self.names = [arrival, *SPECTRAL_FIELDS, "试读上限 / V", "试读下限 / V", "试读均值 / V"]
        if plan.phase:
            self.names[-5:] = [
                "电流通道特征电压 / V",
                "电压通道特征电压 / V",
                "累加周期数",
                "合成器频率 / Hz",
                "每相位时钟计数",
            ]
        if self.timed:
            self.names.append("原厂逻辑时间 / s")
        capacity = plan.count
        if self.timed and plan.paged:
            # Each accepted point advances the logical clock by at least the
            # requested spacing. Include the final whole-second crossing.
            from math import ceil

            from voltlab.acquisition.decoders.adc import single

            seconds = ceil(single(plan.duration_ms / 1000))
            capacity = min(capacity, int(seconds / single(plan.spacing_ms / 1000)) + 1)
        self.values = np.empty((capacity, 1 + self.n + len(self.names)), dtype=float)
        self.frames = Buffer(self.size) if self.timed and plan.paged else []

    def append(self, index, x, point, raw, elapsed, *, native_time=None):
        self.reading(index, x, point, elapsed, native_time=native_time)
        self.frames.append(bytes(raw))

    def reading(self, index, x, point, elapsed, *, native_time=None):
        packet, pilot = point
        if self.timed != (type(native_time) is int):
            raise ValueError("定时阻抗原厂逻辑时间缺失或不应存在")
        self.values[index] = (
            x,
            packet.auxiliary[14],
            *packet.values,
            elapsed,
            *packet.auxiliary,
            *pilot,
            *((native_time,) if self.timed else ()),
        )

    def items(self, title, count, meta):
        items = super().items(title, count, meta)
        if isinstance(self.frames, Buffer):
            frames = self.frames.prefix(count)
        elif isinstance(self.frames, Frames):
            frames = self.frames[:count]
        else:
            frames = tuple(self.frames[:count])
        for name, _ in items:
            name.frames = frames
        return items


class SweepComponents:
    """IMP uses signed imaginary impedance in the receiver, −Im on Nyquist axes."""

    kind = "Z"

    def __init__(self, plan, arrival):
        self.tones = plan.tones
        self.sizes = [t.size for t in plan.tones]
        self.size = max(self.sizes)
        self.names = [
            arrival,
            "两路 ADC 满标度 / V",
            "每路采样数",
            "合成器频率 / Hz",
            "接收指令",
            "累加周期数",
            *SPECTRAL_FIELDS[1:],
        ]
        if plan.low < 100:
            self.names[-2:] = ["电流通道特征电压 / V", "电压通道特征电压 / V"]
        self.values = np.empty((plan.count, 3 + len(self.names)), dtype=float)
        self.frames = []

    def append(self, index, x, point, raw, elapsed, *, tone=None):
        packet, _ = point
        re, im = packet.values
        f, *rest = packet.auxiliary
        if tone is None:
            tone = self.tones[index]
        if f != tone.frequency:
            raise ValueError("频率顺序不符")
        self.values[index] = (
            re,
            -im,
            f,
            elapsed,
            2.5 if tone.high else 10.0,
            tone.n,
            tone.synthesized,
            53 if tone.integrated else 100 if tone.interleaved else 99,
            tone.cycles if tone.integrated else 1,
            *rest,
        )
        self.frames.append(bytes(raw))

    def items(self, title, count, meta):
        view = self.values[:count].T.view()
        view.flags.writeable = False
        name = TraceName(title)
        name.technique = "IMP"
        name.metadata = dict(meta)
        name.frames = tuple(self.frames[:count])
        name.source = dict(zip(self.names, view[3:], strict=True))
        return [(name, ("Z", view[0], view[1], view[2]))]


class MixedComponents(Components):
    """Keep a time trace, both native axes and each raw ADC sum per SSF point."""

    def __init__(self, plan, arrival):
        self.method = plan.method
        self.kind = "t"
        self.labels = ("",)
        self.n = 1
        self.positions = plan.positions
        self.size = max(p.reads for p in self.positions) * 4
        self.names = [
            arrival,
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
        ] + [f"原码 {i + 1} / uint32 LE" for i in range(self.size // 4)]
        self.values = np.zeros((plan.count, 2 + len(self.names)), dtype=float)

    def append(self, index, x, point, raw, elapsed):
        pos = self.positions[index]
        if len(raw) != 4 * pos.reads or len(point.components) != pos.reads:
            raise ValueError("SSF 原码个数与当前段不符")
        self.values[index, : 15 + pos.reads] = (
            x,
            point.value,
            elapsed,
            int(bool(point.overflow)),
            pos.segment,
            pos.step,
            int(pos.sweep),
            pos.mv,
            pos.step * pos.interval_ms / 1000 if pos.sweep else pos.native_x,
            pos.native_x if pos.sweep else 0.0,
            pos.interval_ms,
            point.volts,
            point.charge or 0.0,
            pos.reads,
            pos.divider,
            *(int.from_bytes(raw[i : i + 4], "little") for i in range(0, len(raw), 4)),
        )
