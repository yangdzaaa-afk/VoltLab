"""CHI600E manual, PDF pp. 53–92. Fields describe an offline experiment."""

GROUPS = {
    "扫描与脉冲": [
        ("cv", "循环伏安", "ei el eh pn cl v si endE qt sens auto aux"),
        ("lsv", "线性扫描", "ei ef openCircuit v si qt sens auto aux"),
        ("scv", "阶梯波伏安", "ei ef si segments period sample qt sens"),
        ("tafel", "Tafel 扫描", "ei ef segments slow si hold qt sens auto"),
        ("dpv", "差分脉冲伏安", "ei ef si amp width sample period qt sens"),
        ("npv", "常规脉冲伏安", "ei ef si width sample period qt sens"),
        ("dnpv", "差分常规脉冲", "ei ef si amp width1 width2 sample period open1 qt sens"),
        ("swv", "方波伏安", "ei ef si amp freq qt sens"),
        ("acv", "交流伏安", "ei ef si amp freq period qt sens auto bias"),
        ("shacv", "二次谐波交流", "ei ef si amp freq period qt sens auto bias"),
        ("ftacv", "傅里叶交流伏安", "ei ef segments amp freq total points qt sens"),
        ("hmv", "流体力学调制", "ei ef si rpm modfreq modulation cycles qt sens"),
    ],
    "计时与电解": [
        ("it", "恒电位 i-t", "ei duration dt charge qt sens scales aux"),
        ("ca", "计时电流", "ei el eh pn count pulse fast qt sens aux durationPolicy"),
        ("cc", "计时电量", "ei ef count pulse fast qt sens durationPolicy"),
        ("be", "控制电位电解", "ei beRunTime ratio dt pre preTime duration charge beGuard sens auto"),
        ("dpa", "差分脉冲电流", "ei clean cleanT open1 e1 t1 e2 t2 repeat qt sens scales"),
        (
            "ddpa",
            "双差分脉冲",
            "ei clean cleanT open1 e1 t1 e2 t2 clean2 cleanT2 open2 e3 t3 e4 t4 repeat qt sens scales",
        ),
        ("tpa", "三脉冲电流", "ei e1 t1 open1 e2 t2 e3 t3 incr ef repeat qt sens scales"),
        (
            "ipad",
            "积分脉冲检测",
            "ei t1 peak forward ret backward stay stayT ox oxT red redT repeat qt sens scales",
        ),
        ("step", "多电位阶跃", "ei steps cycles dt qt sens electrode durationPolicy"),
        ("ssf", "扫描与阶跃", "ei sequence si dt qt sens aux"),
    ],
    "阻抗与噪声": [
        (
            "eis",
            "交流阻抗",
            "ei high low ppd amp impedance qt auto sens lineHz bias avgHigh avgLow n1 n2 n3 n4 n5",
        ),
        ("impt", "阻抗随时间", "ei freq amp duration zdt zcycles qt auto sens lineHz bias"),
        ("impe", "阻抗随电位", "ei ef freq amp si zcycles qt auto sens lineHz bias"),
        ("ocp", "开路电位", "duration dt el eh clockPolicy"),
        ("ecn", "电化学噪声", "duration dt signal gain qt sens"),
    ],
    "恒流与溶出": [
        (
            "cp",
            "计时电位",
            "current anodic cathTime anTime el eh lowT highT initial switch segments dt controlRange aux clockPolicy",
        ),
        ("cpcr", "电流斜坡", "current final rate el eh dt clockPolicy"),
        ("istep", "多电流阶跃", "currents cycles el eh dt controlRange clockPolicy"),
        ("psa", "电位溶出", "ei deposit ef current dt qt duration psaGuard"),
    ],
}

FIELDS = {
    "ei": ("初始电位 / V", "0.2"),
    "ef": ("终止电位 / V", "0.7"),
    "el": ("低电位 / V", "0.0"),
    "eh": ("高电位 / V", "0.8"),
    "pn": ("起始方向", "p"),
    "cl": ("扫描段数", "4"),
    "v": ("扫速 / mV s⁻¹", "50"),
    "si": ("电位间隔 / mV", "1"),
    "qt": ("静置时间 / s", "2"),
    "sens": ("灵敏度 / A V⁻¹", "1e-4"),
    "duration": ("时长 / s", "60"),
    "dt": ("采样周期 / s", "0.1"),
    "charge": ("累计电量截止 / C", ""),
    "psaGuard": ("溶出保护时长 / s", ""),
    "beRunTime": ("正式电解运行时间 / s", ""),
    "beGuard": ("未达截止时保护时长 / s", ""),
    "high": ("高频 / Hz", "100000"),
    "low": ("低频 / Hz", "0.1"),
    "ppd": ("点数 / 十倍频", "10"),
    "amp": ("振幅 / mV", "5"),
    "freq": ("频率 / Hz", "10"),
    "period": ("周期 / s", "0.5"),
    "width": ("脉宽 / s", "0.05"),
    "e3": ("第三电位 / V", "0.1"),
    "steps": ("电位 V · 秒", "0.2:5,0.5:10"),
    "currents": ("电流 mA · 秒", "1:5,-1:5"),
    "current": ("电流 / mA", "1"),
    "final": ("终止电流 / mA", "2"),
    "endE": ("指定末段终点 / V", ""),
    "segments": ("段数", "1"),
    "slow": ("扫速 / mV s⁻¹", "1"),
    "hold": ("折返停留 / s", "0"),
    "sample": ("采样窗 / s", "0.005"),
    "width1": ("第一脉宽 / s", "0.02"),
    "width2": ("第二脉宽 / s", "0.02"),
    "total": ("总采样点数", "8192"),
    "points": ("每周期点数", "32"),
    "rpm": ("中心转速 / rpm", "1600"),
    "modfreq": ("调制频率 / Hz", "2"),
    "modulation": ("调制参数 / rpm", "100"),
    "count": ("阶跃次数", "2"),
    "pulse": ("每步时长 / s", "1"),
    "fast": ("采样周期 / s", "0.001"),
    "ratio": ("终止电流比 / %", "1"),
    "pre": ("预电解电位 / V", "0.1"),
    "preTime": ("预电解 / s", "0"),
    "clean": ("清洗电位 / V", "0.1"),
    "cleanT": ("清洗时长 / s", "0"),
    "clean2": ("第二组清洗 / V", "0.1"),
    "cleanT2": ("第二组清洗 / s", "0"),
    "e1": ("第一电位 / V", "0.2"),
    "e2": ("第二电位 / V", "0.4"),
    "e4": ("第四电位 / V", "0.3"),
    "t1": ("第一时长 / s", "0.1"),
    "t2": ("第二时长 / s", "0.1"),
    "t3": ("第三时长 / s", "0.1"),
    "t4": ("第四时长 / s", "0.1"),
    "repeat": ("循环次数", "100"),
    "incr": ("第三步递增 / mV", "0"),
    "peak": ("峰值电位 / V", "0.7"),
    "forward": ("正扫 / s", "0.2"),
    "ret": ("返回电位 / V", "0.2"),
    "backward": ("反扫 / s", "0.2"),
    "stay": ("保持电位 / V", "0.2"),
    "stayT": ("保持 / s", "0.1"),
    "ox": ("氧化电位 / V", "0.8"),
    "oxT": ("氧化 / s", "0.1"),
    "red": ("还原电位 / V", "0.0"),
    "redT": ("还原 / s", "0.1"),
    "cycles": ("重复次数", "1"),
    "sequence": ("扫描与阶跃", "0.2:0.7:50:0.7:3,0.7:0.2:50:0.2:3"),
    "avgHigh": ("≥ 1 kHz 平均因子", "1"),
    "avgLow": ("1–999 Hz 平均数", "1"),
    "n1": ("0.1–1 Hz 周期数", "1"),
    "n2": ("0.01–0.1 Hz 周期数", "1"),
    "n3": ("1–10 mHz 周期数", "1"),
    "n4": ("0.1–1 mHz 周期数", "1"),
    "n5": ("更低频周期数", "1"),
    "zcycles": ("低频周期数", "1"),
    "zdt": ("采样周期 / s", "2"),
    "anodic": ("阳极电流 / mA", "-1"),
    "cathTime": ("阴极时长 / s", "10"),
    "anTime": ("阳极时长 / s", "10"),
    "lowT": ("低电位保持 / s", "0"),
    "highT": ("高电位保持 / s", "0"),
    "rate": ("电流扫速 / mA s⁻¹", "0.1"),
    "deposit": ("沉积时间 / s", "30"),
}

BOOL = [("off", "关闭"), ("on", "开启")]
OPTIONS = {"pn": [("p", "正向"), ("n", "负向")]}
for key, label, choices in [
    ("auto", "自动量程", BOOL),
    ("aux", "同步辅助信号", BOOL),
    ("openCircuit", "以开路电位为扫描中心", BOOL),
    ("open1", "首步开路", BOOL),
    ("open2", "第二组清洗开路", BOOL),
    ("electrode", "工作电极 1", [("on", "接通"), ("off", "断开")]),
    ("scales", "实时电流标度数", [(v, v) for v in "123"]),
    (
        "bias",
        "直流电流偏置",
        [
            ("off", "关闭"),
            ("below001", "0.01 Hz 低频段"),
            ("below1", "低于 1 Hz"),
            ("below100", "低于 100 Hz"),
            ("on", "开启"),
            ("range", "按量程（旧方案，无法测量）"),
        ],
    ),
    ("lineHz", "低频积分工频", [("50", "50 Hz"), ("60", "60 Hz")]),
    (
        "impedance",
        "高频测量方式",
        [
            ("single", "单频（逐频 FFT）"),
            ("multisine", "多频傅里叶（无法测量）"),
            ("galv", "恒流（无法测量）"),
        ],
    ),
    ("signal", "噪声通道", [("both", "电位和电流"), ("e", "电位"), ("i", "电流")]),
    ("gain", "电位增益", [(str(v), f"×{v}") for v in (1, 10, 100, 1000)]),
    ("initial", "起始极性", [("c", "阴极"), ("a", "阳极")]),
    ("switch", "切换优先级", [("time", "时间"), ("potential", "电位")]),
    ("durationPolicy", "阶跃时长处理", [("exact", "保持输入时长"), ("native", "按原厂取完整采样窗")]),
    ("clockPolicy", "采样间隔策略", [("exact", "保持输入间隔"), ("native", "计数超限时按原厂倍增")]),
    ("controlRange", "电流量程", [("shared", "共用量程"), ("separate", "分段切换")]),
]:
    FIELDS[key] = (label, choices[0][0])
    OPTIONS[key] = choices


def option_choices(tech, key):
    """Choices for one technique, even if another method shares its field name."""
    if (tech, key) == ("cp", "aux"):
        return (("off", "关闭"), ("on", "外部电压"), ("current", "控制电流监视"))
    return OPTIONS.get(key, ())


VOLTAGES = "ei el eh ef endE pre clean clean2 e1 e2 e3 e4 peak ret stay ox red".split()
METHODS = {k: (name, keys.split()) for group in GROUPS.values() for k, name, keys in group}


def sensitivity_code(sensitivity):
    """Resolve a validated Decimal in A/V to an exact physical decade."""
    from decimal import Decimal

    for code in range(1, 13):
        if sensitivity == Decimal(10) ** -code:
            return code
    raise ValueError("sens 尚无对应的固定十进制量程编码")


def acquisition_fields(tech, fields):
    """New form controls can be absent on designs from older versions."""
    required = set(METHODS[tech][1])
    optional = {
        "eis": "lineHz",
        "impt": "lineHz",
        "impe": "lineHz",
        "psa": "psaGuard",
        "be": "sens beRunTime",
        "ipad": "scales",
        "lsv": "openCircuit",
        "ssf": "aux",
        "ca": "durationPolicy",
        "cc": "durationPolicy",
        "step": "durationPolicy",
        "cp": "clockPolicy",
        "cpcr": "clockPolicy",
        "ocp": "clockPolicy",
        "istep": "clockPolicy",
    }.get(tech)
    if optional and isinstance(fields, dict):
        required -= set(optional.split()) - fields.keys()
    return required


CODES = {"it": "i-t", "eis": "IMP", "ocp": "OCPT"}
PAGES = dict(
    zip(
        "cv lsv scv tafel ca cc dpv npv dnpv swv acv shacv ftacv it dpa ddpa tpa ipad be hmv ssf step eis impt impe cp cpcr istep psa ecn ocp".split(),
        (
            53,
            55,
            57,
            58,
            59,
            61,
            63,
            64,
            65,
            66,
            67,
            68,
            69,
            70,
            71,
            72,
            74,
            76,
            78,
            79,
            80,
            81,
            82,
            84,
            85,
            86,
            88,
            89,
            90,
            91,
            92,
        ),
    )
)
LABELS = {
    "hmv": {"cycles": "每步调制周期数"},
    "be": {"ei": "电解电位 / V", "duration": "预览时段 / s", "dt": "记录间隔 / s"},
    "cp": {"current": "阴极电流 / mA", "dt": "记录间隔 / s"},
    "psa": {"ei": "沉积电位 / V", "current": "溶出电流幅值 / mA", "duration": "溶出预览 / s"},
    "ipad": {"ei": "起始电位 / V", "t1": "起始保持 / s"},
    "dpa": {"open1": "清洗开路"},
    "ddpa": {"open1": "首组清洗开路"},
    "dnpv": {"open1": "基底开路"},
    "it": {"ei": "保持电位 / V", "duration": "最长采集时长 / s"},
    "impt": {"ei": "直流电位 / V", "bias": "直流电流偏置"},
    "eis": {"ei": "直流电位 / V", "bias": "直流电流偏置"},
    "impe": {"bias": "直流电流偏置"},
}
