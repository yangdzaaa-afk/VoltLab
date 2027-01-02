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
    signed: bool = False
    zero: bool = False

    def convert(self, raw):
        try:
            if isinstance(raw, bool):
                raise ValueError
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            raise ValueError("请填写" + self.label) from None
        result = (value + self.offset) * self.scale
        if not math.isfinite(result):
            raise ValueError(self.label + "必须是有限数")
        if self.zero and result < 0:
            raise ValueError(self.label + "不能为负")
        if not (self.signed or self.zero) and result <= 0:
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
    "formal": Input("标准电位 E°", "V", "0.25", 1, signed=True),
    "red": Input("还原态扩散系数 Dᵣ", "cm²/s", "1.2e-5", 1e-4),
    "oxid": Input("氧化态扩散系数 Dₒ", "cm²/s", "1e-5", 1e-4),
    "jump": Input("电位变化 ΔE（带符号）", "mV", "50", 1e-3, signed=True),
    "limit": Input("极限电流幅值 Iʟ", "µA", "100", 1e-6),
    "half": Input("半波电位 E½", "V", "0.25", 1, signed=True),
    "transition": Input("过渡时间 τ", "s", "6"),
    "forward": Input("正向阶跃时长 τ", "s", "0.5"),
    "sample": Input("正向采样时刻 t𝒻", "s", "0.4"),
    "charge": Input("双电层电量 Qdl", "µC", "1", 1e-6, signed=True),
    "coverage": Input("初始吸附量 Γₒ", "nmol/cm²", "0.4", 1e-5, zero=True),
    "elapsed": Input("阶跃后时间 t", "ms", "5", 1e-3, zero=True),
    "kinetic": Input("动力学电流幅值 Iₖ", "µA", "80", 1e-6),
    "modulation": Input("转速调制参数 Δr", "rpm", "100", math.tau / 60, zero=True),
    "phase_time": Input("调制时间 t", "s", "0.025", 1, zero=True),
    "flow": Input("汞流量 m", "mg/s", "1.5"),
    "drop": Input("滴落时间 tₘₐₓ", "s", "3"),
    "speed": Input("标准速率常数 k°", "cm/s", "0.01", 1e-2),
    "na": Input("决速步电子数 nₐ", "", "1"),
    "red_conc": Input("还原态浓度 cᵣ", "mmol/L", "2"),
    "ox_conc": Input("氧化态浓度 cₒ", "mmol/L", "1"),
    "sigma": Input("Warburg 系数 σ", "Ω·s⁻¹ᐟ²", "100"),
    "ct": Input("电荷转移电阻 Rct", "Ω", "50", 1, zero=True),
    "ru": Input("未补偿电阻 Ru", "Ω", "10", 1, zero=True),
    "cd": Input("总双电层电容 Cd", "µF", "20", 1e-6, zero=True),
    "small": Input("脉冲幅值 ∣ΔE∣", "mV", "5", 1e-3),
    "eta": Input("电位差 ΔE", "mV", "1", 1e-3, signed=True),
    "integral": Input("积分面电容 Cᵢ", "µF/cm²", "20"),
    "pzc": Input("零电荷电位 Ez", "V", "0.2", 1, signed=True),
    "bias": Input("电极电位 E", "V", "0.1", 1, signed=True),
    "adsorption": Input("吸附系数比 bₒ/bᵣ", "1", "2"),
    "surface_k": Input("表面速率常数 k°", "s⁻¹", "1"),
    "reaction": Input("后续反应速率常数 k", "s⁻¹", "10"),
    "second": Input("二级速率常数 k", "L/(mol·s)", "100", 1e-3),
    "reagent": Input("共反应物浓度 Cz", "mmol/L", "50"),
    "thickness": Input("膜厚 ℓ", "µm", "2", 1e-6),
    "metal": Input("膜内金属浓度 c", "mmol/L", "1"),
    "backward": Input("逆反应速率常数 kᵦ", "s⁻¹", "1"),
    "mercury": Input("汞中扩散系数 Dₘ", "cm²/s", "1e-5", 1e-4),
    "radius": Input("汞滴半径 r₀", "mm", "0.5", 1e-3),
}


def convert(keys, values):
    if not isinstance(values, dict):
        raise ValueError("请填写计算参数")
    data = {k: INPUTS[k].convert(values.get(k)) for k in keys}
    if "n" in data and not data["n"].is_integer():
        raise ValueError("电子转移数必须是正整数")
    if "na" in data and (not data["na"].is_integer() or data["na"] > data.get("n", math.inf)):
        raise ValueError("决速步电子数须为正整数且不能超过总电子数")
    if "alpha" in data and not 0 < data["alpha"] < 1:
        raise ValueError("此单步模型的传递系数须在 0 与 1 之间")
    return data
