"""Contextual notes on VoltLab's ideal setpoints. These do not predict a device response."""

from voltlab.experiments.methods import CODES, GROUPS, PAGES

SWEEP_RULES = (
    "randles surface levich koutecky scan_charge cv_width surface_width irrev_width thin thin_irrev "
    "surface_irrev cv_irrev cv_irrev_peak thin_peak linear cv_half ads_peak ads_irrev_peak preceding "
    "preceding_half following catalytic"
)

# Time below is for the active stage unless a note explicitly includes quiet time.
# The displayed numbers come from experiments.station.program, never from this text.
METHOD_INFO = {
    "cv": (
        "t扫 = Σ |E终 − E始| / v　　Δt = ΔE / v",
        "沿起扫方向逐段计算。首段从初始电位出发，末段可以提前停在设定终点。两段常构成一次往返。检查起扫方向和圈数后再比较峰位。",
        SWEEP_RULES,
    ),
    "lsv": (
        "t扫 = |E终 − E始| / v　　Δt = ΔE / v",
        "把扫速和电位间隔换成相同的电位单位。扫速翻倍时，同一电位范围的扫描用时减半。只对传质和动力学条件适用的区间使用下面的关系。",
        SWEEP_RULES + " strip mercury_strip",
    ),
    "scv": (
        "v平均 = ΔE / P　　t扫 = 步数 × 周期 P",
        "每级末端取样，采样窗不得超过半个阶梯周期。不能整除时预览把最后一级缩短至终点。阶梯程序的取样窗口与连续线性扫描不同。",
        "half_wave wave drop_end drop_mean drop_cap drop_cap_mean",
    ),
    "tafel": (
        "η = a + b log₁₀(|j| / j单位)",
        "实验设计先按扫速估计时长，往返时另计折返停留。分析时只选同一反应支近似线性的区间，检查电流正负号、面积、RHE 换算与 iR 修正。多条曲线需确认共同标度后分别拟合、核对测点与各自系数；改变电位参比后重新确认拟合区间和平衡电位。斜率单位为 mV/dec。",
        "tafel overpotential tafel_net",
    ),
    "dpv": (
        "P = t基底 + t脉冲　　v平均 = ΔE / P",
        "比较脉冲前和脉冲末的采样窗。负振幅会改变脉冲方向。脉冲幅值、阶梯步长和采样延时是三个不同的量。",
        "pulse dp_peak dp_width",
    ),
    "npv": (
        "t基底 = P − t脉冲",
        "每轮先回到起始电位，再将脉冲推至下一个电位，靠近脉冲末端采样。自动测量可选 S 形波，检查波前和平台是否都有足够点数。",
        "normal half_wave",
    ),
    "dnpv": (
        "t基底 = P − t₁ − t₂",
        "两个脉冲分别在末端取样，横轴按第一脉冲电位标记。采样窗至多为较短脉宽的一半。选择开路时，波形中相应时段留空。",
        "",
    ),
    "swv": (
        "P = 1 / f　　t半 = 1 / (2f)　　v平均 = ΔE f",
        "同一级电位上有正向和反向两个半周期。分析差值峰时请确认左侧通道。对照单个方向的电流能帮助判断差值的来源。",
        "square",
    ),
    "acv": (
        "E(t) = E阶梯 + ΔE sin(2πft)",
        "交流激励叠加在每级直流电位上。每级需容纳至少一个完整周期。注意区分基频响应、同相与正交分量，以及交流峰值与峰峰值。",
        "ac half_wave phase",
    ),
    "shacv": (
        "f响应 = 2f激励",
        "施加基频正弦扰动，查看二次谐波响应。幅值还受偏置、相位与模型影响，不可直接套用一次谐波峰电流式。",
        "",
    ),
    "ftacv": (
        "f采样 = f × 每周期点数　　t采集 = 总点数 / f采样",
        "试读曲线 → 谐波与频谱。每周期 4 点只显示基频，8 点可到 3 次，16 点及以上可到 6 次。逐周期振幅、交流有效值和原厂平均绝对偏差定义不同。局部图显示前三个激励周期。",
        "",
    ),
    "hmv": (
        "r(t) = [√r₀ + √r调 sin(2πft)]²",
        "每周期 200 个转速设定值。第一点在起始电位加一步处，余量不足一步时不补点。试读使用两路合成信号做有符号差分。转速为设定值，未驱动外设。",
        "levich koutecky mod_amp mod_current mod_speed",
    ),
    "it": (
        "N = ⌊t采集 / Δt⌋",
        "恒电位记录电流随时间的变化。积分时使用采样时刻并核对电流方向。只有满足扩散控制等前提时才用下式估算电流。",
        "cottrell charging",
    ),
    "ca": (
        "N = 步数 × ⌊t阶跃 / Δt⌋",
        "从初始电位按起始方向跳至高限或低限。比较不同阶跃时，各段时间从对应的跳变重新计起，反向阶跃受前一段的浓度分布影响。",
        "cottrell reverse reverse_ratio charging reverse_charge",
    ),
    "cc": (
        "Q(t) = ∫ I(t) dt　　Q总 = Q扩散 + Q双电层 + Q吸附",
        "电位切换产生的双电层充电和吸附项都可能影响截距。对扩散段可核对电量与时间平方根的关系。原始列已是电量时请勿再次作电流积分。",
        "anson faraday total_charge reverse_charge",
    ),
    "be": (
        "Q = ∫ I(t) dt",
        "分开预电解和正式电解。预览的时长用于观察设定电位，实际结束取决于电流等判据。注意核对电流方向、目标反应和法拉第效率。",
        "faraday decay charging log_decay",
    ),
    "dpa": (
        "P = t清洗 + t₁ + t₂",
        "清洗时段不采样，每对脉冲分别在后半程取样。差值、各分量和原始采样时刻应一起核对。",
        "",
    ),
    "ddpa": (
        "P = t清洗₁ + t₁ + t₂ + t清洗₂ + t₃ + t₄",
        "每个周期含两对脉冲，清洗和开路时间也会计入时长。检查各组电位和对应的分量后再解释差分信号。",
        "",
    ),
    "tpa": (
        "P = t₁ + t₂ + t₃",
        "在第三脉冲后半程采样。第三电位逐次改变时，循环覆盖起点和终点，最后一个步长可能缩短。",
        "",
    ),
    "ipad": (
        "P = Σ t阶段　　Q窗 = ∫窗 I(t) dt",
        "六个阶段组成一个周期。预览用浅色阴影标记积分区，周期总时长和积分窗口长度需分别核对。",
        "",
    ),
    "step": (
        "N = 重复次数 × Σ ⌊t步 / Δt⌋",
        "在分步表里选中起始格，可从 Excel 或 Origin 粘贴电位和时长两列数字。每一步单独取完整的采样间隔数。应用前可恢复原表。",
        "",
    ),
    "ssf": (
        "t有效 = Σ |ΔE扫描| / v + Σ t阶跃",
        "电位扫描与定时阶跃交替。预览跳过不足 10 mV 的扫描，以及不足 1 ms 或少于 3 点的阶跃。两种横轴的通道分开分析。",
        "",
    ),
    "eis": (
        "N = ⌈每十倍频程点数 × log₁₀(f高 / f低)⌉ + 1",
        "频率按对数步进，末点落在下限。Nyquist 图纵轴使用 −Im Z。变换到 Bode 视图后先检查频率范围，拟合需同时检查残差。",
        "corner rct half_wave phase warburg zw faradaic cell_real cell_imag",
    ),
    "impt": (
        "N = ⌊t记录 / Δt记录⌋",
        "在固定频率下观察阻抗随时间的变化。记录间隔和交流周期各有含义，单一频率的时间序列无法替代完整频谱。",
        "warburg zw faradaic cell_real cell_imag",
    ),
    "impe": (
        "N = ⌈|E终 − E始| / ΔE⌉ + 1",
        "在固定频率改变直流偏置，点数包含起点和终点。波形横轴为点号，真实耗时还取决于逐点稳定及测量过程。",
        "warburg zw faradaic cell_real cell_imag",
    ),
    "ocp": (
        "N = ⌊t记录 / Δt⌋",
        "开路记录电位，预览的纵轴是安排的采样间隔数。不会预测开路电位。导入数据后可按参比、pH 和温度换算到 RHE。",
        "",
    ),
    "ecn": (
        "f采样 = 1 / Δt",
        "不施加程序激励。确认记录的是电流、电位还是辅助通道，再检查单位、增益和采样间隔。预览只显示时间安排。",
        "",
    ),
    "cp": (
        "N时间优先 = Σ ⌊t段 / Δt⌋",
        "恒流段记录电位，限位保持段记录电流。时间优先也可能因提前达到限值而换向。快速采样时两段共用量程，检查小电流是否低于输出分辨率。",
        "sand quarter chrono chrono_irrev",
    ),
    "cpcr": (
        "t斜坡 = |I终 − I始| / |dI/dt|",
        "电流按给定斜率线性变化。点数按调整后的间隔计算，包含最后一个有效读数。若提前越过电位限值，实际时长可能缩短。",
        "",
    ),
    "istep": (
        "N = 重复次数 × Σ ⌊t步 / Δt⌋",
        "可从 Excel 或 Origin 粘贴电流和时长两列数字。超过点数上限会延长记录间隔，短于 1 ms 或一个采样周期的步骤会跳过。共用量程时核对最小电流的分辨率。",
        "quarter chrono chrono_irrev",
    ),
    "psa": (
        "t示意 = t沉积 + t静置 + t溶出预览",
        "沉积阶段按读数时刻观察电流，溶出阶段按采样间隔观察电位。预览只画溶出电流幅值，溶出用时随实际响应而变。",
        "quarter chrono chrono_irrev",
    ),
}


def methods():
    rows = []
    for group, members in GROUPS.items():
        for key, title, _ in members:
            relation, text, rules = METHOD_INFO[key]
            code = CODES.get(key, key.upper())
            rows.append(
                dict(
                    id="method-" + key,
                    title=code + " · " + title,
                    code=code,
                    category="实验方法",
                    group=group,
                    page=PAGES[key],
                    relation=relation,
                    note=text,
                    rules=rules.split(),
                )
            )
    return rows
