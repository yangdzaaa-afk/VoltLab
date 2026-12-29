"""Recalculate an archived current/voltage pair for every visible frequency."""

import numpy as np

from voltlab.acquisition.decoders import window_review
from voltlab.data.reference import reference


def comparisons(items):
    for index, item in enumerate(items, 1):
        if not window_review.available(item):
            continue
        label, (kind, x, _, f) = item
        meta, src = label.metadata, label.source
        re, im = window_review.review(item)
        data = {"点号": np.arange(1, len(re) + 1), "频率 / Hz": f if kind == "Z" else src["频率 / Hz"]}
        if kind == "ZT":
            data["时间 / s"] = x
        bias = x if kind == "ZE" else src.get("参比偏置 / V")
        if bias is not None:
            data["参比偏置 / V"] = bias
            if design := meta.get("试读方案"):
                data["偏置 / V vs. RHE（原方案）"] = bias + reference(design["ref"])
        data.update({"复算实部 / Ω": re, "复算虚部 / Ω": im})
        for key in (
            "幅值 / Ω",
            "相位 / °",
            "理论实部 / Ω",
            "理论虚部 / Ω",
            "幅值修正系数",
            "修正后预期实部 / Ω",
            "修正后预期虚部 / Ω",
            "复阻抗相对偏差 / %",
            "目标频点",
            "电流频点",
            "电压频点",
            "窗内采样周期 / s",
            "电流灵敏度 / (A V⁻¹)",
            "电压放大倍数",
        ):
            if key in src:
                data[key] = src[key]
        yield (
            f"阻抗复算{index}",
            [
                "原始双通道采样窗",
                "'" + str(label),
                "逐窗复算一致",
                "虚部按 Im(Z) 列出，Nyquist 图纵轴为 −Im(Z)",
            ],
            list(data),
            list(data.values()),
        )
