"""Maintain one bounded matrix of fully decoded samples and expose read-only prefixes."""

import numpy as np

from voltlab.acquisition.decoders.charge_adc import Charge, SweepStep
from voltlab.acquisition.decoders.fft_adc import SPECTRAL_FIELDS, Window
from voltlab.acquisition.decoders.potential_adc import Potential
from voltlab.acquisition.decoders.pulse_adc import Pulse
from voltlab.data.noise import pair as pair_noise


def fft_traces(a, spec, info, source, title, name_type):
    info.update(
        {
            "每点读取次数": spec.n * 2,
            "每路窗长": spec.n,
            "坐标来源": "随窗给定",
            "第二通道满标度 / V": spec.second_scale,
            "第二通道零点 / V": spec.second_zero,
            "第二通道增益": spec.second_gain,
            "接收范围": "已接受的三字节双路 FFT 窗，不含重测和量程判定",
        }
    )
    values = []

    def push(label, data):
        name = name_type(title + (" · " + label if label else ""))
        name.technique = spec.method
        name.scan = None
        name.source = source
        name.metadata = dict(info)
        if label:
            name.metadata["通道"] = label
        values.append((name, data))

    x, re, im = a[:3]
    if spec.method == "IMP":
        source.pop("频率 / Hz", None)
        neg_im = -im
        neg_im.flags.writeable = False
        push("", ("Z", re, neg_im, x))
    else:
        kind = "ZE" if spec.method == "IMPE" else "ZT"
        for label, y in (("|Z|", source["幅值 / Ω"]), ("Re", re), ("Im", im)):
            push(label, (kind, x, y, None))
    return values


class Samples:
    def __init__(self, spec):
        potential = False
        labels = ()
        fft = isinstance(spec, Window)
        if fft:
            cols = list(SPECTRAL_FIELDS)
            nbase = 3
            multi = True
            has_current = has_overflow = has_code = with_q = False
        else:
            potential = isinstance(spec, Potential)
            multi = potential or isinstance(spec, (Pulse, Charge, SweepStep))
            with_q = spec.charge if multi else spec.method in ("CV", "LSV", "CA", "i-t")
            labels = spec.labels if multi else ("",)
            has_code = spec.mode == 14 or spec.method == "BE" or (potential and bool(spec.codes))
            has_overflow = spec.overflow_at is not None and spec.method not in (
                "OCPT",
                "ACV",
                "SHACV",
                "BE",
            )
            has_current = spec.current if potential else spec.method != "OCPT"
            cols = ["ADC 计数", "校准后 / V"]
            if potential:
                cols = [f"ADC 计数 {j + 1}" for j in range(len(spec.channel))]
                cols += [f"换算电压 {j + 1} / V" for j in range(len(spec.channel))]
                cols += spec.extras
            elif isinstance(spec, (Charge, SweepStep)):
                n = 2 if isinstance(spec, SweepStep) and spec.dual else 1
                cols = [f"ADC 计数 {j + 1}" for j in range(n)]
                cols += [f"换算电压 {j + 1} / V" for j in range(n)]
                cols += spec.extras
            elif multi:
                probe = spec.sample(bytes(spec.size), 1, 0.0)
                cols = [f"ADC 计数 {j + 1}" for j in range(len(probe.counts))]
                cols += [f"换算电压 {j + 1} / V" for j in range(len(probe.volts))]
                cols += [
                    "状态字节" if spec.method == "HMV" else f"辅助电压 {j + 1} / V"
                    for j in range(len(probe.auxiliary))
                ]
            if has_current:
                cols.append("灵敏度 / (A V⁻¹)")
            if has_overflow:
                cols.append("溢出标志")
            if has_code:
                cols.append("量程码")
            if with_q:
                cols.append("接收累积电量 / C")
            nbase = len(labels) + 1
        # Split the exact original bytes into integers of <= 5 bytes. Each
        # has an exact roundtrip through numeric tables and VLT floating columns.
        groups = [(j, min(j + 5, spec.size)) for j in range(0, spec.size, 5)] if spec.size <= 80 else []
        cols.extend(f"原码字节 {i + 1}–{j} / LE" for i, j in groups)
        if spec.length * (len(cols) + nbase) > 24_000_000:
            raise ValueError("接收记录超过当前一次导入的容量")
        self.potential = potential
        self.labels = labels
        self.fft = fft
        self.frames = [] if fft else None
        self.multi = multi
        self.has_current = has_current
        self.has_overflow = has_overflow
        self.has_code = has_code
        self.with_q = with_q
        self.cols = cols
        self.groups = groups
        self.nbase = nbase

        self.spec = spec
        self.count = 0
        self.rows = np.empty((min(2048, spec.length), nbase + len(cols)), dtype=float)

    def append(self, points, data, xs):
        """Publish only when every coordinate, channel and auxiliary value is complete."""
        spec = self.spec
        start = self.count
        stop = start + len(points)
        if stop > self.spec.length:
            raise ValueError("超过计划点数")
        if stop > len(self.rows):
            capacity = min(self.spec.length, max(stop, 2 * len(self.rows)))
            expanded = np.empty((capacity, self.rows.shape[1]), dtype=float)
            expanded[:start] = self.rows[:start]
            self.rows = expanded
        rows = self.rows[start:stop]
        for j, p in enumerate(points):
            row = (
                [next(xs), *p.values, *p.counts, *p.volts, *p.auxiliary]
                if self.multi
                else [next(xs), p.value, p.adc, p.volts]
            )
            if self.has_current:
                row.append(p.sensitivity)
            if self.has_overflow:
                row.append(p.overflow)
            if self.has_code:
                row.append(p.code)
            if self.with_q:
                row.append(p.charge)
            offset = j * spec.size
            row.extend(int.from_bytes(data[offset + a : offset + b], "little") for a, b in self.groups)
            rows[j] = row

        if not np.isfinite(rows).all():
            raise ValueError("接收信号中有非有限值")
        if self.fft:
            needed = len(points) * spec.size
            if len(data) < needed:
                raise ValueError("双通道原始采样窗未收齐")
            self.frames.extend(bytes(data[i : i + spec.size]) for i in range(0, needed, spec.size))
        self.count += len(points)

    def traces(self, capture, name_type):
        spec = self.spec
        title = capture.title
        rec = capture.receiver
        axis, origin = capture.axis, capture.origin
        state = capture.status
        blocks = capture.blocks
        h = capture.digest
        a = self.rows[: self.count].T.view()
        a.flags.writeable = False
        origin_text = "合成自检" if origin == "synthetic" else "外部字节 · 未验证"
        title = f"{title} · {origin_text}" + (" · 片段" if state == "异常截断" else "")
        source = dict(zip(self.cols, a[self.nbase :], strict=True))
        info = {
            "格式": "VoltLab 接收记录 VLRX/1",
            "来源": origin_text,
            "方法": spec.method,
            "接收状态": state,
            "设备结束": "没有设备确认",
            "采样模式": spec.mode,
            "有效点数": self.count,
            "计划点数": spec.length,
            "输入块数": blocks,
            "换算字节数": rec.offset,
            "每点字节数": spec.size,
            "ADC 满标度 / V": spec.full_scale,
            "ADC 零点 / V": spec.adc_zero,
            "ADC 增益": spec.adc_gain,
            "坐标来源": "按给定实验参数推算",
            "完整输入块 SHA-256": h.hexdigest(),
        }
        if capture.design is not None:
            info["试读方案"] = capture.design
            if capture.note:
                from .sweep_trial import describe as describe_sweep

                info["试读说明"] = capture.note
                if not self.fft:
                    describe_sweep(spec, capture.design, source, self.count)
        if hasattr(rec, "drive"):
            source.update(rec.drive.columns(self.count))
            info.update(rec.metadata())
        if not self.groups and not self.fft:
            info["原始字节"] = "每点超过 80 字节，原始内容请保留 VLRX 文件"
        if capture.issue:
            info["恢复提示"] = capture.issue
        if self.fft:
            info["原始采样窗 / B"] = spec.size
            periods = (
                np.full(self.count, spec.settings[0][1], dtype=float)
                if len(spec.settings) == 1
                else np.fromiter((row[1] for row in spec.settings[: self.count]), dtype=float)
            )
            periods.flags.writeable = False
            source["窗内采样周期 / s"] = periods
            if capture.design is not None and capture.note:
                from .impedance_trial import describe

                describe(spec, capture.design, a, source)
            items = fft_traces(a, spec, info, source, title, name_type)
            frames = tuple(self.frames)
            for name, _ in items:
                name.frames = frames
            return items
        scan = spec.rate * 1000 if not self.multi and spec.rate else None
        info.update(
            {
                "每点读取次数": len(spec.widths) if self.multi else spec.reads,
                "累积除数": spec.divider,
                "采样间隔 / s": spec.interval,
            }
        )
        if spec.positive:
            info["电流方向"] = "氧化为正" if spec.positive == "anodic" else "还原为正"
        if spec.method in ("FTACV", "HMV") and "frequency" in axis:
            from .modulated_stream import describe

            info.update(describe(spec, axis))
        if self.has_overflow:
            info["溢出点数"] = rec.overflows
            info["溢出阈值 / V"] = spec.overflow_at
        if scan:
            info["扫速 / mV s⁻¹"] = scan
            info["电位间隔 / V"] = spec.step
            info["起始电位 / V"] = axis["start"]
            info["上限电位 / V"] = axis["high"]
            info["下限电位 / V"] = axis["low"]
        if self.has_code:
            info["特殊量程分支"] = int(spec.special_range)
        if self.potential:
            if spec.method == "ECN":
                info["显示平均点数"] = 1
                info["坐标来源"] = "按 ECN 主机逐点累加单精度时间，不做抽点平均"
                if self.with_q:
                    info["电量方向"] = "按方向切换前的电流累积，与显示的正负号可能不同"
                if spec.channel == "IU":
                    info["第二通道满标度 / V"] = spec.second_scale
                    info["第二通道零点 / V"] = spec.second_zero
                    info["第二通道增益"] = spec.second_gain
            if spec.channel != "I":
                info["电压放大倍数"] = spec.amplification
            if spec.codes:
                info["状态 2 和 3 的量程码"] = list(spec.codes)
        elif isinstance(spec, Charge):
            info["电量来源"] = "专用标定" if spec.initial else "电流逐点累积"
            info["电量方向"] = "接收累积电量在显示符号切换之前保存"
            if spec.initial:
                info["初始读数"] = list(spec.initial)
                info["电量标定除数"] = spec.calibration
                info["奇偶标志修正"] = int(spec.tagged)
            k = spec.kind
        elif isinstance(spec, SweepStep):
            info["当前分段"] = "扫描" if spec.phase == "sweep" else "阶跃"
            info["每通道每点读取次数"] = spec.reads
            if spec.dual:
                info["第二通道满标度 / V"] = spec.second_scale
                info["第二通道零点 / V"] = spec.second_zero
                info["第二通道增益"] = spec.second_gain
            k = spec.kind
        elif self.multi:
            if spec.pulse is not None:
                info["脉冲幅度 / V"] = spec.pulse
            if spec.divisors:
                info["各分量除数"] = list(spec.divisors)
            if spec.cycles:
                info["相位分组前计数"] = spec.cycles
            if spec.method in ("ACV", "SHACV", "BE"):
                info["溢出说明"] = "此分支未判定溢出"
            k = spec.kind
        else:
            k = "V" if spec.method == "OCPT" else "t" if spec.method in ("CA", "i-t") else "E"
        if spec.method == "TPA" and "third" in axis:
            k = "E"
        if spec.method in ("DPA", "DDPA", "TPA", "IPAD") and capture.design is not None and capture.note:
            from .pulse_trial import describe as describe_pulse

            describe_pulse(spec, axis, capture.design, source, info, a)
        labels = self.labels
        if capture.program is not None:
            from .potential_stream import describe as describe_program

            describe_program(capture, info, source, a[1])
            if spec.method == "SSF":
                labels = ("电流",)
                k = "t"
        out = []

        def emit(label, kind, y):
            name = name_type(title + (" · " + label if label else ""))
            name.technique = spec.method
            name.scan = scan
            name.source = source
            if spec.method == "BE" and kind == "C":
                name.source = {**source, "原表电流 / A": a[1]}
            name.metadata = dict(info)
            if label:
                name.metadata["通道"] = label
            out.append((name, (kind, a[0], y, None)))

        for j, label in enumerate(labels, 1):
            emit(label, spec.kinds[j - 1] if self.potential else k, a[j])
        if spec.method == "BE":
            emit("电量", "C", source["接收累积电量 / C"])
        return pair_noise(out)
