"""Existing bounded method mappings shared by preview and acquisition.

No selection of test load, session state, or device I/O. Keep unsupported
combinations explicit until their full variable encoders are available.
"""

from decimal import Decimal

from voltlab.acquisition import dummy

from .bench_impedance import impedance, integer, number, symmetric

PULSE_SCAN = frozenset(("dpv", "npv", "dnpv", "swv", "acv", "shacv"))
PULSE_TIMED = frozenset(("dpa", "ddpa", "tpa"))


def scan(method, raw):
    a = number(raw["ei"])
    if method == "scv":
        if (
            number(raw["si"]) != 4
            or number(raw["period"]) != Decimal("0.2")
            or number(raw["sample"]) != Decimal("0.0167")
            or number(raw["segments"]) != 1
        ):
            raise ValueError("SCV 内阻仅支持 4 mV、200 ms 周期、16.7 ms 采样窗及单段")
        rate = 20
    else:
        rate = number(raw["slow"] if method == "tafel" else raw["v"])
        if number(raw["si"]) != 1 or rate not in dummy.RATES:
            raise ValueError("内阻扫描仅支持 1 mV 步长、10/20/50/100 mV/s")
        if method == "tafel" and (number(raw["segments"]) != 1 or number(raw["hold"]) != 0):
            raise ValueError("TAFEL 内阻仅支持单段，不支持折返停留")
    if method == "cv":
        lo, hi = number(raw["el"]), number(raw["eh"])
        up = raw["pn"] == "p"
        if a != 0 or lo != -hi or number(raw["cl"]) != 2 or str(raw["endE"]).strip():
            raise ValueError("内置 CV 仅支持从 0 V 开始、对称上下限、2 段、不指定末段终点")
        width = symmetric(lo, hi, dummy.SPANS)
    else:
        b = number(raw["ef"])
        up, width = a < b, symmetric(a, b, dummy.SPANS)
    return dict(method=method.upper(), width=width, rate=int(rate), up=up)


def chrono(method, raw):
    if number(raw["ei"]) != 0:
        raise ValueError("CA/CC 内阻仅支持起始电位 0 V")
    if method == "ca":
        width = symmetric(number(raw["el"]), number(raw["eh"]), dummy.STEP_MV["CA"])
        up = raw["pn"] == "p"
    else:
        end = number(raw["ef"]) * 1000
        if abs(end) not in dummy.STEP_MV["CC"]:
            raise ValueError("CC 内阻仅支持 ±15 或 ±20 mV")
        width, up = int(abs(end)), end > 0
    hold = integer(number(raw["pulse"]) * 1000, "每段毫秒")
    if hold not in dummy.HOLD_MS or number(raw["pulse"]) != 100 * number(raw["fast"]):
        raise ValueError("CA/CC 内阻每段仅支持 500、1000、2000 ms 和准确 100 点")
    return dict(
        method=method.upper(),
        width=width,
        hold_ms=hold,
        segments=integer(raw["count"], "阶跃次数"),
        up=up,
    )


def step(raw):
    if number(raw["ei"]) != 0 or raw["electrode"] != "on":
        raise ValueError("STEP 内阻仅支持从 0 V 开始并接通内部工作电极")
    rows = str(raw["steps"]).strip().replace("，", ",").replace("：", ":").replace("\n", ",").split(",")
    parsed = [tuple(number(v) for v in line.split(":")) for line in rows]
    return dict(
        method="STEP",
        levels=[integer(v * 1000, "电位 mV") for v, _ in parsed],
        durations_ms=[integer(t * 1000, "持续 ms") for _, t in parsed],
        sample_ms=integer(number(raw["dt"]) * 1000, "采样 ms"),
        cycles=integer(raw["cycles"], "循环次数"),
    )


def pulse_scan(method, raw):
    a, b = number(raw["ei"]), number(raw["ef"])
    up = a < b
    if method in ("acv", "shacv"):
        width = symmetric(a, b, dummy.SPANS)
        if (
            number(raw["si"]) != 2
            or number(raw["amp"]) != 5
            or number(raw["period"]) != Decimal("0.2")
            or raw["bias"] != "off"
        ):
            raise ValueError("交流内阻仅支持 2 mV 步长、5 mV 正弦和 200 ms 周期，无直流偏置附件")
        return dict(method=method.upper(), width=width, frequency=integer(raw["freq"], "频率"), up=up)
    if method == "dnpv":
        width = symmetric(a, b, dummy.pulses.LIMITS)
        if (
            number(raw["si"]) != 1
            or number(raw["amp"]) != 5
            or any(number(raw[k]) != Decimal("0.05") for k in ("width1", "width2"))
            or number(raw["sample"]) != Decimal("0.0167")
            or raw["open1"] != "off"
        ):
            raise ValueError(
                "DNPV 仅支持 1 mV 步长、5 mV 激励、双 50 ms 脉冲、16.7 ms 采样窗，首段不开放电极"
            )
        return dict(
            method="DNPV", width=width, period_ms=integer(number(raw["period"]) * 1000, "周期 ms"), up=up
        )

    cfg = dict(
        method=method.upper(),
        start_mv=integer(a * 1000, "起点 mV"),
        end_mv=integer(b * 1000, "终点 mV"),
        step_mv=integer(raw["si"], "增量 mV"),
    )
    if method != "npv":
        cfg["amplitude_mv"] = integer(raw["amp"], "幅度 mV")
    if method == "swv":
        hz = cfg["frequency"] = integer(raw["freq"], "频率 Hz")
        legacy = hz in (5, 10, 20)
        period_ms = 1000 // hz if legacy else None
    else:
        period_ms = cfg["period_ms"] = integer(number(raw["period"]) * 1000, "周期 ms")
        cfg["width_ms"] = integer(number(raw["width"]) * 1000, "脉宽 ms")
        cfg["sample_us"] = integer(number(raw["sample"]) * 1_000_000, "采样窗 µs")
        legacy = cfg["width_ms"] == 50 and cfg["sample_us"] == 16700 and period_ms in (100, 200)
    # Keep existing signed program identities and historical VLT replay stable.
    width = abs(cfg["start_mv"])
    if (
        legacy
        and width in dummy.pulses.LIMITS
        and a == -b
        and cfg["step_mv"] == 1
        and cfg.get("amplitude_mv", 5) == 5
    ):
        return dict(method=method.upper(), width=width, period_ms=period_ms, up=up)
    return cfg


def pulse_timed(method, raw):
    if number(raw["ei"]) != 0 or raw["scales"] != "1" or raw["open1"] != "off":
        raise ValueError("计时脉冲内阻只支持 0 V 起始、单显示量程和无开路清洗")
    if method == "tpa":
        first, other = number(raw["e2"]), number(raw["e3"])
        if number(raw["e1"]) != 0 or number(raw["incr"]) != 0 or number(raw["ef"]) != other:
            raise ValueError("TPA 内阻只支持首段 0 V、第三段固定、不扫掠终点")
        times = [number(raw[k]) for k in ("t1", "t2", "t3")]
    else:
        first, other = number(raw["e1"]), number(raw["e2"])
        if number(raw["clean"]) != 0:
            raise ValueError("内阻清洗段只支持 0 V")
        times = [number(raw[k]) for k in ("cleanT", "t1", "t2")]
        if method == "ddpa":
            if (
                number(raw["clean2"]) != 0
                or number(raw["e3"]) != other
                or number(raw["e4"]) != first
                or raw["open2"] != "off"
            ):
                raise ValueError("DDPA 第二组须为 0 V 清洗、反序两脉冲，不支持开路")
            times += [number(raw[k]) for k in ("cleanT2", "t3", "t4")]
    if first != -other or abs(first) * 1000 not in dummy.amperometric.WIDTHS or len(set(times)) != 1:
        raise ValueError("计时脉冲内阻仅支持 ±5/10 mV 等幅反向、所有阶段相同时长")
    return dict(
        method=method.upper(),
        width=int(abs(first) * 1000),
        phase_ms=integer(times[0] * 1000, "阶段 ms"),
        cycles=integer(raw["repeat"], "重复次数"),
        up=first > 0,
    )


def complex_inner(method, raw):
    if method == "ipad":
        return dict(
            method="IPAD",
            levels=[
                integer(number(raw[k]) * 1000, "电位 mV")
                for k in ("ei", "peak", "ret", "stay", "ox", "red")
            ],
            durations_ms=[
                integer(number(raw[k]) * 1000, "时长 ms")
                for k in ("t1", "forward", "backward", "stayT", "oxT", "redT")
            ],
            cycles=integer(raw["repeat"], "重复次数"),
        )
    if method == "ssf":
        if number(raw["ei"]) != 0:
            raise ValueError("SSF 内阻仅支持起始电位 0 V")
        rows = (
            str(raw["sequence"])
            .strip()
            .replace("，", ",")
            .replace("：", ":")
            .replace("\n", ",")
            .split(",")
        )
        pairs = [
            [integer(number(v) * (1 if j == 2 else 1000), "扫阶参数") for j, v in enumerate(r.split(":"))]
            for r in rows
        ]
        return dict(
            method="SSF",
            pairs=pairs,
            sample_ms=integer(number(raw["dt"]) * 1000, "采样间隔 ms"),
            increment=integer(raw["si"], "扫描增量 mV"),
        )
    if (
        number(raw["ei"]) != 0
        or number(raw["amp"]) != 5
        or number(raw["total"]) != dummy.ft_resistor.TOTAL
    ):
        raise ValueError("FTACV 内阻仅支持起始 0 V、5 mV 激励、8192 点")
    stop = number(raw["ef"]) * 1000
    return dict(
        method="FTACV",
        width=integer(abs(stop), "终点 mV"),
        up=stop > 0,
        segments=integer(raw["segments"], "扫描段数"),
        frequency=integer(raw["freq"], "频率"),
        period_points=integer(raw["points"], "每周期点数"),
    )


def configuration(method, raw):
    if method in ("cv", "lsv", "scv", "tafel"):
        return scan(method, raw)
    if method in ("ca", "cc"):
        return chrono(method, raw)
    if method == "step":
        return step(raw)
    if method in PULSE_SCAN:
        return pulse_scan(method, raw)
    if method in PULSE_TIMED:
        return pulse_timed(method, raw)
    if method in ("ipad", "ssf", "ftacv"):
        return complex_inner(method, raw)
    if method in ("eis", "impe"):
        return impedance(method, raw)
    raise ValueError("该方法没有对应的台架参数映射")
