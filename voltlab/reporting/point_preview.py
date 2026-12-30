"""Render an editable segment. Retain the double-precision samples on the Python side."""

import base64
from uuid import uuid4

import numpy as np

from voltlab.analysis.core import number
from voltlab.analysis.points import moved, nearest
from voltlab.analysis.processing import derive, integer, required, slices
from voltlab.data.bench import internal
from voltlab.data.units import display_gain, impedance_axis, scale_current
from voltlab.reporting.paper import chart

Y_LABELS = {
    "E": "Current (A)",
    "t": "Current (A)",
    "index": "Current (A)",
    "C": "Charge (C)",
    "V": "Potential (V, raw ref)",
    "U": "Voltage (V)",
    "Q": "Δf (Hz)",
    "ZE": "Z (Ω)",
    "ZT": "Z (Ω)",
    "Z": "|Z| (Ω)",
}
UNITS = {
    "E": "A",
    "t": "A",
    "index": "A",
    "C": "C",
    "V": "V",
    "U": "V",
    "Q": "Hz",
    "ZE": "Ω",
    "ZT": "Ω",
    "Z": "Ω",
}


class Segment:
    def __init__(self, items, options, request):
        sources = derive(items, options)
        self.operation = request.get("operation")
        if self.operation not in ("snip", "replace"):
            raise ValueError("请选择修改单点或去除首尾")
        if int(options.get("limit") or 100) != 100:
            raise ValueError("请先回到 100% 查看完整的曲线")
        if len(sources) != 1 and self.operation == "replace":
            raise ValueError("修改单点时请只选中一条处理后的曲线")
        trace = integer(request, "trace", 0, 0, len(sources) - 1)
        name, (k, x, y, _) = sources[trace]
        if k == "Z" and self.operation == "replace":
            raise ValueError("复阻抗不能单独替换一列")
        self.kind = k
        self.ylabel = impedance_axis([name]) if k in ("ZT", "ZE") else Y_LABELS[k]
        self.label = str(name)
        self.n = len(x)
        self.token = uuid4().hex
        self.names = [str(v) for v, _ in sources]
        self.trace = trace
        self.parts = slices(name, k, x) if self.operation == "replace" else [slice(0, len(x))]
        idx = integer(request, "index", 1, 1, self.n) - 1
        if request.get("part") is not None:
            self.part = integer(request, "part", 1, 1, len(self.parts))
        else:
            self.part = next(i for i, s in enumerate(self.parts, 1) if s.start <= idx < s.stop)
        self.block = self.parts[self.part - 1]
        if self.block.stop - self.block.start < 2:
            raise ValueError("这段少于两个点，无法绘图")
        self.initial = idx if self.block.start <= idx < self.block.stop else self.block.start
        self.x = x[self.block]
        self.y = y[self.block]
        potential_label = (
            "Applied potential (V)"
            if internal(name)
            else "Potential (V vs. RHE)"
            if options.get("shift")
            else "Potential (V, raw ref)"
        )
        if k == "V":
            self.ylabel = potential_label
        self.shift = number(options, "shift") if k in ("E", "V", "ZE") else 0.0
        self.yshift = self.shift if k == "V" else 0.0
        self.display_x = self.x + self.shift if k in ("E", "ZE") else self.x
        self.raw_y = self.y
        if k == "Z":
            self.display_x = np.arange(1, len(self.x) + 1, dtype=float)
            self.raw_y = np.hypot(self.x, self.y)
        self.xlabel = (
            potential_label if k in ("E", "ZE") else "Point" if k in ("index", "Z") else "Time (s)"
        )
        if self.operation == "snip":
            self.display_x = np.arange(1, len(self.x) + 1, dtype=float)
            self.xlabel = "Point"
        self.axes = {}
        self.order = {k: v for k, v in (options.get("paper") or {}).items() if k in ("xOrder", "yOrder")}
        if self.operation == "snip":
            self.order.pop("xOrder", None)

    def render(self):
        cfg = dict(unit="auto", chargeUnit="auto", legend="off", fontScale=1.11, **self.order)
        lines = [(self.label, self.display_x, self.raw_y + self.yshift, None)]
        labels, data, _ = scale_current(((self.xlabel, self.ylabel), lines, []), cfg)
        self.gain = display_gain(self.kind, cfg)
        image = chart((labels, data, []), "svg", cfg, geometry=self.axes, editing=True)
        return dict(
            token=self.token,
            kind=self.kind,
            svg=base64.b64encode(image).decode(),
            axes=self.axes,
            gain=self.gain,
            offset=self.yshift,
            count=self.n,
            start=self.block.start + 1,
            end=self.block.stop,
            part=self.part,
            segments=len(self.parts),
            names=self.names,
            trace=self.trace,
            unit=UNITS[self.kind],
            labels=labels,
            selected=self.sample(self.initial - self.block.start),
        )

    def xy(self, i):
        return [float(self.display_x[i]), float((self.raw_y[i] + self.yshift) * self.gain)]

    def sample(self, i):
        return dict(
            index=self.block.start + i + 1,
            x=float(self.x[i]),
            value=float(self.raw_y[i]),
            xy=self.xy(i),
            previous=self.xy(i - 1) if i else None,
            following=self.xy(i + 1) if i + 1 < len(self.x) else None,
        )

    def select(self, request):
        if "x" in request:
            i = nearest(self.display_x, required(request, "x"))
        else:
            i = (
                integer(request, "index", self.initial + 1, self.block.start + 1, self.block.stop)
                - 1
                - self.block.start
            )
        info = self.sample(i)
        if "delta" in request:
            if self.operation != "replace":
                raise ValueError("裁剪不改变单点数值")
            lo, hi = self.axes["y"]
            a, b = sorted((lo / self.gain - self.yshift, hi / self.gain - self.yshift))
            info["new"] = moved(info["value"], a, b, request["height"], request["delta"], upward=lo < hi)
        return info
