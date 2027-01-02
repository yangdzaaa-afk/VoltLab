"""Audited distinctions that cannot be inferred from the presence of a form field.

These are review notes and source references. They must never enable or
disable an instrument. Capability decisions belong to the actual compiler.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Scope:
    encoder: str
    replay: str
    controls: str
    boundary: str
    next_check: str


CATALOG = {
    "cv": Scope(
        "native_adc",
        "sample_sweep",
        "定档 0.1 mV 起、多段换向、指定末点、自动档、辅助电压和运行中手动反扫",
        "末点须在步长网格上。单路高速连续采集受扫速与读数间隔共同约束，延迟回传仅预览",
        "手动反扫已核对收发与原码，转向位置由接收队列推算，端子电位待独立核实。快速尾帧、换向时变档",
    ),
    "lsv": Scope(
        "native_adc",
        "sample_sweep",
        "双向、亚毫伏、自动档、辅助电压、实测开路电位居中与高速连续回传",
        "亚毫伏须定档。高速需单路定档、低于 25 V/s 且每秒约 3000 点以下，延迟回传仅预览",
        "开路读数和两端保护、尾帧与小步长读数",
    ),
    "scv": Scope(
        "linear_adc",
        "sample_linear",
        "阶梯、多段扫描、设置与有效采样窗对照",
        "超过 515.396 s 的周期存在原厂时钟回绕，仅作预览。有效采样窗上限 33.55392 s",
        "多段折返处中止与积分窗",
    ),
    "tafel": Scope(
        "linear_adc",
        "sample_linear",
        "单程或往返、折返停留、自动档",
        "固定 1 mV 读数，不能自动移动非整步终点",
        "换向停留、自动档末帧与慢扫漂移",
    ),
    "dpv": Scope(
        "pulse_scan",
        "sample_pulse",
        "周期 10 ms–50 s、两次独立读数与差值、3/4/5 字节积分",
        "最短 100 µs，不超过半脉宽。510 µs 计数缺失按相邻有效时钟修正，待实测",
        "不同脉宽、首尾双窗及中止",
    ),
    "npv": Scope(
        "pulse_scan",
        "sample_pulse",
        "脉宽 1 ms–10 s、周期 10 ms–50 s、单读数与积分时钟",
        "采样窗保留输入及 2 µs 时钟实际值，短窗和长积分待实测",
        "基底恢复及反向脉冲",
    ),
    "dnpv": Scope(
        "pulse_scan",
        "sample_pulse",
        "不等双脉宽、差值、基底开路、周期至 50 s、采样窗至 500 ms",
        "长窗按 4 或 5 字节接收，第二脉冲与周期余量须同时满足",
        "开路切换、双窗不等时和中止",
    ),
    "swv": Scope(
        "pulse_scan",
        "sample_pulse",
        "1–100000 Hz 请求、分数频率、正反及差分三通道",
        "约 1200 Hz 以上进入缓冲段，无法逐半周实时保护，暂不执行",
        "不同频率的相位、退出与基线",
    ),
    "acv": Scope(
        "sine",
        "sample_sine",
        "基波、四档补偿、变档和同电位重采",
        "按输入频率严格比较，偏置试读不增加曲线点",
        "补偿开启的变档与独立电流对照",
    ),
    "shacv": Scope(
        "sine",
        "sample_sine",
        "二次谐波、四档补偿、自动档与重采",
        "同频边界及同点重试保留原码，实物幅相待核",
        "二次谐波幅相与补偿后残差",
    ),
    "ftacv": Scope(
        "ft_scan",
        "sample_fourier",
        "傅里叶扫描、往返与整块接收",
        "输出与叠加峰值均需核对。高速结束边界待扩证",
        "往返大块读数、提前停止与尾码",
    ),
    "hmv": Scope(
        "hmv_scan",
        "sample_hmv",
        "调制周期、双窗与零转速确认",
        "未开放非零转速驱动",
        "旋转附件标定、转速反馈和停机",
    ),
    "it": Scope(
        "native_adc",
        "it_stream_clock",
        "积分时钟、多标度、辅助电压，设计至 1000 万秒。运行中可增改或撤销附加电量或电流截止",
        "快速缓存待接。流式点数按 32 位请求校验，长记录分块落盘，需留足磁盘空间",
        "新报文记录、长时漂移与掉线恢复",
    ),
    "ca": Scope(
        "native_adc",
        "sample_steps",
        "双向电位阶跃、辅助电压、按整窗执行并保留输入时长",
        "短窗受传输和双通道时钟约束",
        "阶跃瞬态及双通道外部参照",
    ),
    "cc": Scope(
        "native_adc",
        "sample_steps",
        "电位阶跃、分段电荷、快采与可选整窗取样",
        "短窗缓存与超长段的组合待核",
        "积分基线、反向电荷与中止",
    ),
    "be": Scope(
        "electrolysis",
        "sample_be",
        "预电解后单独计时，时间、原始电量和电流比截止。手动或自动档。主段可追加电量或电流截止",
        "手动 1–9 档，10–12 档待核。长记录按时钟及分组核算。保护时长留空时沿用历史默认。预段停止不启动主段",
        "不同固定档、背景稳定性、近零初值与最先到达的截止",
    ),
    "dpa": Scope(
        "chrono_pulse",
        "sample_chrono_pulse",
        "清洗开路、双脉冲、独立计时和标度，短清洗段保留时钟和接通电位",
        "仅完整周期计入曲线，极短转换待核",
        "清洗切换与中途半帧",
    ),
    "ddpa": Scope(
        "chrono_pulse",
        "sample_chrono_pulse",
        "两组清洗、四窗与开路",
        "四窗共享周期边界。两段清洗短于 1 ms 时分别标注零计数",
        "两组开路及清洗段的独立电位",
    ),
    "tpa": Scope(
        "chrono_pulse",
        "sample_chrono_pulse",
        "三脉冲、基底开路、末段步进，按第二脉冲时长切换滤波和量程",
        "末段须匹配完整步长",
        "第三脉冲末点与变向中止",
    ),
    "ipad": Scope(
        "integrated",
        "sample_integrated",
        "清洗、双向斜坡、积分、重复及 1–3 标度显示",
        "受累加器及联合段时约束",
        "积分窗边界与变速斜坡",
    ),
    "step": Scope(
        "native_adc",
        "sample_steps",
        "多电位、循环、分段时长与逐段完整采样窗",
        "单工作电极窗口无独立断开项。旧断开值禁止启动",
        "12 段切换与跨循环边界",
    ),
    "ssf": Scope(
        "ssf_scan",
        "sample_ssf",
        "扫描与阶跃交替、混合帧和同步辅助电压",
        "双路扫速 ≤ 200 mV/s，阶跃采样 ≥ 5 ms。高速集中回传尚无逐点保护",
        "两路同步、扫描与阶跃切换、停止与尾帧",
    ),
    "eis": Scope(
        "frequency",
        "sample_impedance",
        "11 段点密度和手动灵敏度、单频逐点 FFT、相位积分、同步、自动选档、平均和电流偏置",
        "旧版 ft 按原有逐频路径重开。多频固定档仅独立回放，自动档、低频与恒流高频未接入。最低档 99 点另走特殊扫描。0.1–1 mHz 原窗最多 16 周期，扩展仍受累加容量限制",
        "长积分提前停止、补偿、跨频段阻容标准件",
    ),
    "impt": Scope(
        "spectral",
        "fixed_phase",
        "定频窗、按实时时钟存点、换档、补偿",
        "受整窗和采样间隔约束，跨窗时刻需复核",
        "长时阻容稳定性和开补偿的重测",
    ),
    "impe": Scope(
        "spectral",
        "fixed_fft",
        "偏置步进、定频 FFT 或积分、自动档及补偿",
        "须分辨目标频点，跳过不满步长的尾段",
        "逐电位稳定时间、补偿与幅相",
    ),
    "ocp": Scope(
        "native_adc",
        "sample_ocp",
        "开路电位、上下限提示、1 µs 起。可保持原间隔或显式按原厂倍增，显示实际点数和计数回绕",
        "越界仅提示。流式长记录分页。快速缓存 262120 点。经倍增后时长和原厂计时仍相差一个点的组合拒发",
        "缓存首帧、计满点数与主动停止、高输入阻抗参照和漂移",
    ),
    "ecn": Scope(
        "noise",
        "noise",
        "电流、电位、同步噪声与增益，10 ms 至 10 s 采样",
        "单路按各自增益换算，长记录分块写入。双通道按完整帧保存",
        "独立参考或双工作电极、底噪与共模",
    ),
    "cp": Scope(
        "chronopotentiometry",
        "chronopotentiometry",
        "时间或电位优先、保持、辅助电压或控制电流监视、可选原厂间隔倍增",
        "短周期缓存和辅助输入下的保持组合受限",
        "换向阈值、辅助电压极性与控制电流监视的独立标定",
    ),
    "cpcr": Scope(
        "current_ramp",
        "current_ramp",
        "起终电流、斜率、采样时钟、可选原厂间隔倍增及电位保护",
        "微小斜率受控制字分辨率约束，超串口实时监测能力的快时钟仅预览",
        "过零斜坡、超限和提前停止",
    ),
    "istep": Scope(
        "galvanostatic",
        "galvanostatic",
        "多电流、各段至 10 万秒、循环、分段量程、可选原厂间隔倍增",
        "部分快时钟只允许共用量程",
        "阶跃换档、电位限幅与中止",
    ),
    "psa": Scope(
        "stripping",
        "sample_psa",
        "沉积监测、溶出电流、结束标记与保护时长",
        "无结束标记时不得按时长推断完成",
        "原生结束标记、沉积转溶出与真实终点",
    ),
}
