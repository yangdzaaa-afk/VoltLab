"""Explicit lab units in, SI quantities out. These inputs never change the active experiment."""

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class Input:
    label: str
    unit: str
    example: str
    scale: float = 1.0
    offset: float = 0.0

    def convert(self, raw):
        try:
            if isinstance(raw, bool):
                raise ValueError
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("请填写" + self.label) from None
        result = (value + self.offset) * self.scale
        if not math.isfinite(result) or result <= 0:
            raise ValueError(self.label + ("必须高于绝对零度" if self.offset else "必须是正数"))
        return result


INPUTS = {
    "n": Input("电子转移数 n", "", "1"),
    "area": Input("有效面积 A", "cm²", "0.196", 1e-4),
    "conc": Input("体相浓度 c", "mmol/L", "1"),
    "diff": Input("扩散系数 D", "cm²/s", "1e-5", 1e-4),
    "temp": Input("温度 T", "°C", "25", 1, 273.15),
    "rate": Input("扫速 v", "mV/s", "50", 1e-3),
    "surface": Input("表面覆盖量 Γ", "nmol/cm²", "0.4", 1e-5),
    "time": Input("经过时间 t", "s", "1"),
    "current": Input("电流幅值 |I|", "µA", "50", 1e-6),
    "exchange": Input("交换电流 I₀", "µA", "10", 1e-6),
    "viscosity": Input("运动黏度 ν", "cm²/s", "0.01", 1e-4),
    "rpm": Input("转速", "rpm", "1600", math.tau / 60),
    "amount": Input("物质的量 N", "µmol", "10", 1e-6),
    "bulk": Input("溶液体积 V", "mL", "10", 1e-6),
    "transfer": Input("传质系数 k", "cm/s", "0.01", 1e-2),
    "alpha": Input("传递系数 α", "", "0.5"),
    "freq": Input("频率 f", "Hz", "10", math.tau),
    "amplitude": Input("交流峰值 ΔE", "mV", "2", 1e-3),
    "resistance": Input("电阻 R", "Ω", "180"),
    "capacitance": Input("电容 C", "µF", "80", 1e-6),
    "width": Input("采样延时 t", "ms", "50", 1e-3),
    "pulse": Input("脉冲幅值 |ΔE|", "mV", "25", 1e-3),
}


def convert(keys, values):
    if not isinstance(values, dict):
        raise ValueError("请填写计算参数")
    data = {k: INPUTS[k].convert(values.get(k)) for k in keys}
    if "n" in data and not data["n"].is_integer():
        raise ValueError("电子转移数必须是正整数")
    if "alpha" in data and not 0 < data["alpha"] < 1:
        raise ValueError("此单步模型的传递系数须在 0 与 1 之间")
    return data
