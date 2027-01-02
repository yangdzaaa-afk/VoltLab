"""Two distinct BE clocks. Preserve every current group and its original ADC words."""

from voltlab.acquisition.checks.be_history import Storage, run_windows
from voltlab.acquisition.decoders.adc import Receiver, single

from .capture import ColumnBuffer, trial_meta
from .electrolysis import program
from .source import TimedSource


def columns(stage, correct):
    out = ["接收序号", "累计时间 / s", "接收时刻 / s", "接收累积电量 / C", "首组电流和 / A"]
    if correct:
        out.extend(["残余电流 / A", "背景取点数", "扣除电量 / C", "净电量 / C"])
    for i in range(1, stage.timing.group + 1):
        out.extend([f"量程码 {i}", f"累积原码 {i}"])
    return out


class Capture:
    def __init__(self, source):
        self.source = source
        self.channels = [
            ColumnBuffer("t", s.label, s.groups, columns(s, i > 0)) for i, s in enumerate(source.stages)
        ]
        self.blocks = 0
        self.issue = self.waiting = ""
        self.closed = False
        self.residual = None
        self._stage(0)

    def _stage(self, index):
        self.active = index
        self.stage = self.source.stages[index]
        self.spec = self.stage.spec
        self.receiver = Receiver(self.spec)
        self.storage = Storage(self.stage.timing)
        self.stream = self.stage.records()
        self.words = []

    @property
    def counts(self):
        return [c.count for c in self.channels]

    @property
    def count(self):
        return sum(self.counts)

    def _store(self, p, raw):
        self.words.extend((raw[0], int.from_bytes(raw[1:], "little")))
        point = self.storage.feed(p.values[0])
        if not point:
            return
        channel = self.channels[self.active]
        t = single((channel.count + 1) * self.stage.timing.spacing)
        q = point.charge
        values = [
            t,
            point.current,
            self.count + 1,
            self.stage.delay + t,
            point.elapsed,
            q,
            self.storage.first,
        ]
        if self.active:
            background, n = self.residual
            subtract = background * t
            values.extend((background, n, subtract, q - subtract))
        channel.add([*values, *self.words])
        self.words.clear()

    def advance(self, _fp, *, follow=False):
        if self.closed:
            return False
        stage = self.stage
        rec = self.receiver
        if rec.state == "payload":
            if stage.pre:
                self.residual = self.storage.residual()
                self._stage(1)
                return True
            self.finish()
            return False
        # Read complete groups. Split a transfer inside its last ADC word,
        # so even a one-record pre-stage exercises the partial-byte path.
        group = stage.timing.group
        take = min(self.spec.length - rec.count, group * min(1024, max(1, stage.groups // 200)))
        values = [next(self.stream) for _ in range(take)]
        raw = b"".join(values)
        decoded = rec.feed(raw[:-1]) + rec.feed(raw[-1:])
        self.blocks += 2
        if len(decoded) != take or rec.pending or rec.state not in ("payload", "receiving"):
            self.finish(rec.detail or "电解读数未收齐")
            return False
        for p, b in zip(decoded, values, strict=True):
            self._store(p, b)
        if self.words or self.storage.charge != rec.charge:
            raise ValueError("电解分组或电量与逐点接收不一致")
        return True

    def finish(self, issue=""):
        if self.closed:
            return
        self.closed = True
        self.issue = issue
        if not issue and (
            self.receiver.close() != "payload" or tuple(self.counts) != self.source.lengths
        ):
            self.issue = "电解读数未收齐"

    def traces(self, name_type):
        out = []
        before = len(self.channels) == 2
        for channel, s in zip(self.channels, self.source.stages, strict=True):
            meta = {
                **trial_meta(self),
                "电流方向": "氧化为正",
                "电解阶段": "预电解" if s.pre else "正式电解",
                "设定电位 / V": s.level,
                "阶段起点 / s": s.delay,
                "采样模式": s.timing.width,
                "原始间隔 / s": s.timing.interval,
                "记录间隔 / s": s.timing.spacing,
                "每组读数": s.timing.group,
                "累积除数": s.timing.divider,
                "ADC 满标度 / V": 10.0,
                "ADC 零点 / V": 0.0,
                "ADC 增益": 1.0,
                "电路": "1 MΩ 与串联的 1 kΩ、2 mF 并联，初始电容电压为零",
                "预电解点数": self.source.stages[0].groups if before else 0,
                "主段预览点数": self.source.maximum,
            }
            if before and not s.pre:
                meta["扣除依据"] = "预电解末段残余电流 × 正式电解记录时间。累积电量保留原值。"
            if self.issue:
                meta["恢复提示"] = self.issue
            out.append(channel.trace(meta, name_type))
        return out


class Source(TimedSource):
    method = "BE"
    capture_type = Capture

    def __init__(self, design, **settings):
        self.design = design
        self.stages, self.maximum = program(**settings)
        self.title = design["name"] + " · BE · 电解试读"
        self.planned = sum(s.groups for s in self.stages)
        last = self.stages[-1]
        timing = last.timing
        self.note = f"正式电解每 {timing.spacing:.7g} s 记录一次，每组 {timing.group} 个读数。"
        if abs(settings["interval"] - timing.spacing) > 1e-7 * settings["interval"]:
            self.note = f"设定间隔 {settings['interval']:g} s。" + self.note
        if len(self.stages) > 1:
            self.note = f"预电解 {self.stages[0].groups:,} 点，另算扣背景后的净电量。" + self.note
        elif settings["pre_time"]:
            self.note = "原厂此时长跳过预电解。" + self.note
        if last.groups < self.maximum:
            self.note += f"按电流比结束，最多预览 {self.maximum:,} 点。"
        elif (
            settings.get("run_time") is not None
            and run_windows(timing, settings["run_time"], limit=self.maximum * timing.group) is not None
        ):
            self.note += "按正式电解运行时间结束，预电解另行计时。"
        elif settings["ratio"]:
            self.note += "按终止电流比或预览时段结束。"
        else:
            self.note += "电流比为零，试读到预览末尾。"
        if str(design["fields"].get("charge") or "").strip():
            self.note += "电量限值只标记。"
        self.prepare()
