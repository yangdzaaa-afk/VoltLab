"""Offline CP/PSA sources. Their channels share a run, not a sampling clock."""

from contextlib import contextmanager

from voltlab.data import TraceName

from .capture import Capture
from .signals import monitor_count


class TimedSource:
    origin = "synthetic"
    path = None
    phased = True

    def prepare(self):
        capture = self.capture_type(self)
        self.sample_bytes = capture.spec.size
        self.items = capture.traces(TraceName)
        self.lengths = tuple(c.planned for c in capture.channels)
        assert sum(self.lengths) == self.planned

    @contextmanager
    def open(self):
        yield None, self.capture_type(self), None

    @staticmethod
    def verify(_fp, previous):
        return previous


class Source(TimedSource):
    capture_type = Capture

    def __init__(self, plan, voltage_count, design):
        self.plan = plan
        self.method = plan.method
        self.design = design
        self.title = design["name"] + " · " + plan.method + " · 分时试读 · 合成自检"
        self.voltage_count = voltage_count
        self.current_count = monitor_count(plan)
        self.planned = voltage_count + self.current_count
        if (
            not 1 <= voltage_count
            or max(voltage_count, self.current_count) < 2
            or self.planned > 5_000_000
        ):
            raise ValueError("分时试读至少有一路需要 2 点，单次总数不超过 5,000,000 点")
        count = self.current_count
        if plan.method == "CP":
            self.note = f"按设定间隔试读恒流段电位 {voltage_count:,} 点"
            if count:
                self.note += f"和限位保持电流 {count:,} 点"
            self.note += "，横坐标为总历时。只模拟主通道。"
            if not plan.timed:
                self.note += "模拟恰在设定时间触及限值，实际换向时刻取决于样品。"
        else:
            self.note = (
                f"沉积按独立模拟时钟记录 {count:,} 个电流点。"
                f"静置不记点，溶出从零重新计时，按预览时段生成 {voltage_count:,} 个电位点。"
            )
        self.prepare()
