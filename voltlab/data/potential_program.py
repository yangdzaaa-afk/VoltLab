"""Shared, bounded description of timed potential steps and ramp/hold pairs."""

from dataclasses import dataclass, replace
from math import floor

import numpy as np


def intervals(duration, spacing):
    return floor(round(duration / spacing, 8))


@dataclass(frozen=True)
class Span:
    cycle: int
    step: int
    points: int
    dt: float
    mv: float
    to_mv: float | None = None
    duration: float | None = None

    @property
    def sweep(self):
        return self.to_mv is not None

    @property
    def seconds(self):
        return self.duration if self.duration is not None else self.dt * self.points

    def levels(self, order):
        if not self.sweep:
            return self.mv
        return self.mv + (self.to_mv - self.mv) * (self.dt / self.seconds) * order


def _number(v, low, high):
    return type(v) in (int, float) and low <= v <= high


@dataclass(frozen=True)
class Schedule:
    method: str
    initial: float
    quiet: float
    cycles: int
    rows: tuple[Span, ...]

    @property
    def count(self):
        return self.cycles * sum(s.points for s in self.rows)

    @property
    def period(self):
        return sum(s.seconds for s in self.rows)

    @property
    def skipped(self):
        return self.cycles * sum(max(0.0, s.seconds - s.points * s.dt) for s in self.rows)

    def spans(self):
        for cycle in range(1, self.cycles + 1):
            for row in self.rows:
                yield row if cycle == 1 else replace(row, cycle=cycle)

    def times(self):
        for cycle in range(self.cycles):
            start = cycle * self.period
            for span in self.rows:
                for point in range(1, span.points + 1):
                    yield start + span.dt * point
                start += span.seconds

    def columns(self, count):
        """Resolve only the received prefix. Repeated steps retain their original slot numbers."""
        if not 0 <= count <= self.count:
            raise ValueError("实收点数与分段时序不符")
        size = sum(s.points for s in self.rows)
        n = min(count, size)
        slot = np.empty(n)
        level = np.empty(n)
        within = np.empty(n)
        dt = np.empty(n)
        start = 0
        for span in self.rows:
            if start >= n:
                break
            stop = min(n, start + span.points)
            order = np.arange(1, 1 + stop - start)
            part = slice(start, stop)
            slot[part] = span.step
            level[part] = span.levels(order)
            within[part] = order
            dt[part] = span.dt
            start = stop
        if self.method == "SSF":
            return {
                "程序段号": slot,
                "段内点号": within,
                "扫描标志": slot % 2,
                "当前点间隔 / ms": dt * 1000,
                "设定电位 / mV": level,
                "段内时间 / s": within * dt,
            }
        if count > size:
            level = np.resize(level, count)
            slot = np.resize(slot, count)
        return {
            "名义阶跃电位 / V": level / 1000,
            "阶跃号": slot,
            "循环号": 1 + np.arange(count) // size,
        }


def parse(method, data):
    """Validate all slots before reading bytes, even for an interrupted run."""
    if (
        method not in ("CA", "CC", "STEP", "SSF")
        or type(data) is not dict
        or set(data) != {"initial", "quiet", "cycles", "rows"}
    ):
        raise ValueError("分段时序不完整")
    initial, quiet, cycles, rows = (data[k] for k in ("initial", "quiet", "cycles", "rows"))
    chrono = method in ("CA", "CC")
    limit = 320 if chrono else 12
    if not (
        _number(initial, -10.000000001, 10.000000001)
        and _number(quiet, 0, 100000)
        and type(cycles) is int
        and 1 <= cycles <= (10000 if method == "STEP" else 1)
        and type(rows) is list
        and 1 <= len(rows) <= limit
    ):
        raise ValueError("请核对分段时序中的初始值、静置时间、轮次和行数")
    spans = []
    for row in rows:
        if type(row) is not list or len(row) != 5:
            raise ValueError("分段时序需给出段号、时长、采样间隔与起止电位")
        slot, seconds, dt, v, end = row
        low = spans[-1].step if spans else 0
        if not (
            type(slot) is int
            and low < slot <= limit
            and (not chrono or slot == low + 1)
            and _number(seconds, 1e-6, 1e6)
            and _number(dt, 1e-6, 10 if method != "SSF" else 500)
            and _number(v, -10.000000001, 10.000000001)
            and (end is None) == (method != "SSF" or not slot % 2)
            and (end is None or (_number(end, -10.000000001, 10.000000001) and end != v))
            and (not spans or method == "SSF" or dt == spans[0].dt)
            and (not chrono or not spans or seconds == spans[0].seconds)
        ):
            raise ValueError("分段时序的段号、时长、采样间隔或电位有误")
        n = intervals(seconds, dt)
        if n < 1:
            raise ValueError("单段时长短于采样间隔")
        spans.append(Span(1, slot, n, dt, v * 1000, None if end is None else end * 1000, seconds))
    plan = Schedule(method, initial, quiet, cycles, tuple(spans))
    if not 2 <= plan.count <= 5_000_000:
        raise ValueError(f"本次共 {plan.count:,} 点，单次离线接收支持 2 至 5,000,000 点")
    return plan
