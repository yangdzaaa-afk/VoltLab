"""Decode timed CP/PSA trials one piece at a time; voltage and current counts are independent."""

import numpy as np

from voltlab.data.phases import FORMAT

from ..checks.chronopotentiometry import TaggedReader
from ..checks.stripping import DepositionMonitor
from ..decoders.adc import range_base
from .signals import blocks, calibration, epochs


def trial_meta(capture):
    status = "正在接收"
    if capture.closed:
        status = "异常截断" if capture.issue else "收齐预期字节"
        if capture.issue == "已手动结束离线接收":
            status = "手动停止"
    return {
        "格式": FORMAT,
        "来源": "合成自检",
        "方法": capture.source.method,
        "接收状态": status,
        "试读方案": capture.source.design,
        "设备结束": "没有设备确认",
        "分时总点数": capture.count,
        "输入块数": capture.blocks,
        "分时说明": capture.source.note,
    }


class ColumnBuffer:
    """The receiver writes complete rows, with every original ADC field attached."""

    def __init__(self, kind, label, planned, extra):
        self.kind = kind
        self.label = label
        self.planned = planned
        self.extra = extra
        self.data = np.empty((min(512, planned), 2 + len(extra)))
        self.count = 0

    def add(self, values):
        if self.count >= self.planned:
            raise ValueError("超出本通道计划点数")
        if self.count == len(self.data):
            data = np.empty((min(self.planned, 2 * self.count), self.data.shape[1]))
            data[: self.count] = self.data
            self.data = data
        self.data[self.count] = values
        self.count += 1

    def trace(self, meta, name_type):
        arr = self.data[: self.count].T.view()
        arr.flags.writeable = False
        name = name_type(meta["试读方案"]["name"] + " · " + self.label + " · 合成自检")
        name.technique = meta["方法"]
        name.scan = None
        name.source = dict(zip(self.extra, arr[2:], strict=True))
        name.metadata = dict(meta, 通道=self.label, 有效点数=self.count, 计划点数=self.planned)
        return name, (self.kind, arr[0], arr[1], None)


class Capture:
    def __init__(self, source):
        self.source = source
        self.plan = plan = source.plan
        self.psa = plan.method == "PSA"
        self.closed = False
        self.issue = ""
        self.waiting = ""
        self.blocks = 0
        self.spec = voltage = plan.channel(calibration(plan.span))
        current = None
        if not self.psa and source.current_count:
            current = plan.channel(calibration(plan.span), current=True)
        self.receiver = TaggedReader(voltage, current)
        self.stream = blocks(plan, source.voltage_count, source.current_count, voltage, current)
        self.epochs = epochs(plan, source.voltage_count)
        self.phase = next(self.epochs)
        self.within = 0
        self.monitor = DepositionMonitor(plan, calibration(10)) if self.psa else None
        tag_fields = [
            "接收序号",
            "通道内时间 / s",
            "累计时间 / s",
            "程序段号",
            "段内点号",
            "状态字节",
            "ADC 计数",
        ]
        if voltage.mode == 1:
            tag_fields.append("附带字节")
        self.voltage = ColumnBuffer(
            "V",
            "溶出电位" if self.psa else "恒流段电位",
            source.voltage_count,
            tag_fields + ([] if self.psa else ["设定电流 / mA"]),
        )
        if self.psa:
            self.current = ColumnBuffer(
                "t",
                "沉积电流",
                source.current_count,
                [
                    "接收序号",
                    "累计时间 / s",
                    "沉积读数时刻 / ms",
                    "ADC 计数",
                    "原厂监测电量 / C",
                    "首末点间梯形积分 / C",
                ],
            )
        else:
            self.current = ColumnBuffer(
                "t",
                "保持段电流",
                source.current_count,
                tag_fields + ["设定电位 / V", "量程码", "灵敏度 / (A V⁻¹)"],
            )
        self.channels = [self.voltage]
        if source.current_count:
            self.channels.insert(0 if self.psa else 1, self.current)

    @property
    def count(self):
        return self.current.count + self.voltage.count

    @property
    def counts(self):
        return [c.count for c in self.channels]

    def _add(self, p):
        if self.phase is None or self.phase.tag != p.tag:
            raise ValueError("试读状态顺序与给定时序不符")
        phase = self.phase
        self.within += 1
        total = self.plan.duration + self.plan.quiet + p.elapsed if self.psa else p.elapsed
        fields = [self.count + 1, p.time, total, phase.segment, self.within, p.tag, p.raw, *p.extra]
        if p.tag < 2:
            if not self.psa:
                fields.append((self.plan.cathodic, self.plan.anodic)[p.tag])
            self.voltage.add([p.time if self.psa else p.elapsed, p.value, *fields])
        else:
            code = self.receiver.current.codes[p.tag - 2]
            self.current.add([p.elapsed, p.value, *fields, phase.start, code, range_base(code)])
        if self.within == phase.points:
            self.within = 0
            self.phase = next(self.epochs, None)

    def _monitor(self, times, words):
        for t, n in zip(times, words, strict=True):
            p = self.monitor.append(int(t), int(n).to_bytes(4, "little"))
            elapsed = p.elapsed_ms / 1000
            self.current.add(
                [
                    elapsed,
                    p.current,
                    self.count + 1,
                    elapsed,
                    p.elapsed_ms,
                    p.raw,
                    p.native_charge,
                    self.monitor.integral,
                ]
            )

    def advance(self, _fp, *, follow=False):
        if self.closed:
            return False
        block = next(self.stream, None)
        if block is None:
            self.finish()
            return False
        self.blocks += 1
        if type(block) is tuple:
            self._monitor(*block)
        else:
            for point in self.receiver.feed(block):
                self._add(point)
            if self.receiver.error:
                self.finish(self.receiver.error)
        return True

    def finish(self, issue=""):
        if self.closed:
            return
        self.closed = True
        self.issue = issue
        if not issue:
            try:
                self.receiver.finish()
                if tuple(self.counts) != self.source.lengths:
                    raise ValueError("通道点数未收齐")
            except ValueError as exc:
                self.issue = str(exc)

    def traces(self, name_type):
        plan = self.plan
        meta = {
            **trial_meta(self),
            "电压满标度 / V": plan.span,
            "电压放大倍数": plan.amp,
            "电位采样间隔 / s": plan.timing.interval,
            "电流方向": "氧化为正" if plan.positive == "anodic" else "还原为正",
        }
        if self.issue:
            meta["恢复提示"] = self.issue
        if self.psa:
            meta.update(
                {
                    "沉积时长 / s": plan.duration,
                    "静置时间 / s": plan.quiet,
                    "监测量程码": plan.monitor_range,
                    "沉积电位 / V": plan.dep,
                    "终止电位 / V": plan.end,
                    "溶出电流幅值 / mA": plan.ma,
                }
            )
        else:
            meta.update(
                {
                    "下限电位 / V": plan.low,
                    "上限电位 / V": plan.high,
                    "实际计数": list(plan.counts),
                    "恒流段数": plan.segments,
                    "首段状态": int(plan.first == "a"),
                }
            )
        return [c.trace(meta, name_type) for c in self.channels]
