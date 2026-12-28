"""Searchable formula cards and calculators. Every input and result carries its own unit."""

from dataclasses import dataclass
from typing import Callable

from voltlab.analysis.equations import models
from voltlab.analysis.equations.units import INPUTS


@dataclass(frozen=True)
class Rule:
    name: str
    expression: str
    condition: str
    fields: str
    result: str
    unit: str
    factor: float
    calculate: Callable

    def description(self, key):
        return dict(
            key=key,
            name=self.name,
            expression=self.expression,
            condition=self.condition,
            fields=[
                dict(key=k, label=INPUTS[k].label, unit=INPUTS[k].unit, example=INPUTS[k].example)
                for k in self.fields.split()
            ],
            result=self.result,
            unit=self.unit,
        )


RULES = {
    "randles": Rule(
        "可逆扩散峰 · Randles–Ševčík",
        "|Iₚ| = 0.4463 nFAc √(nFDv / RT)",
        "平面电极、半无限线性扩散、可逆电荷转移。取峰电流绝对值。电容背景、吸附和未补偿电阻会影响比较。",
        "n area conc diff rate temp",
        "峰电流幅值",
        "µA",
        1e6,
        models.randles,
    ),
    "surface": Rule(
        "可逆表面峰",
        "|Iₚ| = n²F²AΓv / (4RT)",
        "电活性物种限于表面，反应可逆且位点相互作用可忽略。此时电流与扫速成正比。",
        "n area surface rate temp",
        "峰电流幅值",
        "µA",
        1e6,
        models.surface,
    ),
    "cottrell": Rule(
        "扩散电流 · Cottrell",
        "|I(t)| = nFAc √(D / πt)",
        "平面电极充分阶跃至传质极限。溶液静止，支持电解质充足，忽略对流和充电电流，t 从阶跃瞬间计。",
        "n area conc diff time",
        "扩散电流幅值",
        "µA",
        1e6,
        models.cottrell,
    ),
    "anson": Rule(
        "扩散电量 · Anson",
        "|Qᴅ(t)| = 2nFAc √(Dt / π)",
        "对 Cottrell 电流从 0 到 t 积分后的扩散项。实测电量还可能包含双电层充电和吸附物种的反应电量。",
        "n area conc diff time",
        "扩散电量幅值",
        "µC",
        1e6,
        models.anson,
    ),
    "sand": Rule(
        "恒流过渡时间 · Sand",
        "τ = πD (nFAc / 2|I|)²",
        "恒定总电流、平面半无限扩散且初始浓度均匀。过渡时间是界面反应物耗尽的理想估计，不能代替实测切换时间。",
        "n area conc diff current",
        "过渡时间",
        "s",
        1,
        models.sand,
    ),
    "levich": Rule(
        "旋转圆盘极限电流 · Levich",
        "|Iʟ| = 0.620 nFAc D²ᐟ³ √ω / ν¹ᐟ⁶",
        "稳定层流、传质控制、恒定转速。ν 是运动黏度，ω = 2π × rpm / 60。调制实验只能用它估算相应恒速下的量级。",
        "n area conc diff viscosity rpm",
        "极限电流幅值",
        "µA",
        1e6,
        models.levich,
    ),
    "faraday": Rule(
        "法拉第电解定律",
        "|Q| = nFN",
        "按目标反应电流效率 100% 估计。N 是按反应计量关系定义的物质的量。实际总电量可能包含副反应和充电贡献。",
        "n amount",
        "理论电量",
        "C",
        1,
        models.faraday,
    ),
    "decay": Rule(
        "恒电位电解的电流衰减",
        "I(t) / I₀ = exp(−kAt / V)",
        "假设充分混合、传质系数与体积恒定，扣除背景后使用同一方向的电流。以 10 为底取对数，结果为 −kAt / (V ln 10)。",
        "area transfer bulk time",
        "剩余电流占比",
        "%",
        100,
        models.decay,
    ),
    "tafel": Rule(
        "单支 Tafel 斜率",
        "|b| = ln(10) RT / (α nF)",
        "只用于单步电荷转移、单支占主导且传质影响可忽略的区间。这里的 α 指该支的有效传递系数。实测斜率由所选窗口拟合。",
        "n alpha temp",
        "理论斜率幅值",
        "mV/dec",
        1e3,
        models.tafel,
    ),
    "rct": Rule(
        "电荷转移电阻",
        "Rct = RT / (nFI₀)",
        "平衡附近的小信号电荷转移模型。I₀ 是总交换电流。若传入电流密度，所得电阻的量纲会改变。",
        "n exchange temp",
        "电荷转移电阻",
        "Ω",
        1,
        models.rct,
    ),
    "corner": Rule(
        "理想并联 RC 的特征频率",
        "fₘₐₓ = 1 / (2πRC)",
        "单个理想并联 RC，取 −Im Z 的最大值。串联纯电阻只平移实轴。多个时间常数或常相位元件需要另行拟合。",
        "resistance capacitance",
        "特征频率",
        "Hz",
        1,
        models.corner,
    ),
    "normal": Rule(
        "常规脉冲极限电流",
        "|Iʟ| = nFAc √(D / πt)",
        "理想扩散控制，脉冲前浓度已充分恢复。延时 t 从脉冲上升沿算至采样时刻，取瞬时极限值。",
        "n area conc diff width",
        "极限电流幅值",
        "µA",
        1e6,
        models.normal,
    ),
    "pulse": Rule(
        "差分脉冲峰电流",
        "|ΔIₚ| = nFAc √(D / πt) tanh(nF|ΔE| / 4RT)",
        "可逆平面扩散模型的幅值近似。t 从脉冲上升沿计，|ΔE| 为单次电位跃变。有限采样窗、背景和脉冲间残留会改变实测峰高。",
        "n area conc diff width pulse temp",
        "差分峰电流幅值",
        "µA",
        1e6,
        models.pulse,
    ),
    "ac": Rule(
        "小振幅交流峰电流",
        "|Iₚ| = n²F²Ac √(ωD) ΔE / (4RT)",
        "可逆平面扩散下的一次谐波法拉第电流。ω = 2πf。ΔE 取正弦峰值，需远小于 RT/(nF)。不含双电层电流。",
        "n area conc diff freq amplitude temp",
        "一次谐波峰值",
        "µA",
        1e6,
        models.ac,
    ),
}
