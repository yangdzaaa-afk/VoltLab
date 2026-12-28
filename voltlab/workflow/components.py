"""Store the independent readings that form one pulse point, without rounding raw words."""

import numpy as np

from voltlab.acquisition.decoders.pulse_adc import GROUPS, TIMED, WIDTH
from voltlab.data import TraceName


def group_labels(method, kind):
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
