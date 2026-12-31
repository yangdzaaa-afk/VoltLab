"""Existing bounded method mappings shared by preview and acquisition.

No selection of test load, session state, or device I/O. Keep unsupported
combinations explicit until their full variable encoders are available.
"""

from voltlab.acquisition import dummy

from .bench_impedance import impedance, integer, number, symmetric

PULSE_SCAN = frozenset(("dpv", "npv", "dnpv", "swv", "acv", "shacv"))
PULSE_TIMED = frozenset(("dpa", "ddpa", "tpa"))


def scan(method, raw):
    a = number(raw["ei"])
    if method in ("scv", "tafel"):
        b = number(raw["ef"])
        cfg = dict(
            method=method.upper(),
            start_mv=integer(a * 1000, "起始电位 mV"),
            end_mv=integer(b * 1000, "终点电位 mV"),
            step_mv=integer(raw["si"], "步长 mV"),
            segments=integer(raw["segments"], "扫描段数"),
        )
        legacy = a == -b and abs(cfg["start_mv"]) in dummy.SPANS and cfg["segments"] == 1
        if method == "scv":
            cfg.update(
                period_ms=integer(number(raw["period"]) * 1000, "阶梯周期 ms"),
                sample_us=integer(number(raw["sample"]) * 1000000, "采样窗 µs"),
            )
            if not legacy or (cfg["step_mv"], cfg["period_ms"], cfg["sample_us"]) != (4, 200, 16700):
                return cfg
            rate = 20
        else:
            if number(raw["hold"]) != 0:
                raise ValueError("Tafel 折返停留时序尚未核实")
            rate = number(raw["slow"])
            cfg.update(rate_uv_s=integer(rate * 1000, "扫速 µV/s"))
            if not legacy or cfg["step_mv"] != 1 or rate not in dummy.RATES:
                return cfg
    else:
        rate = number(raw["v"])
        if number(raw["si"]) != 1 or rate not in dummy.RATES:
            raise ValueError("内阻扫描仅支持 1 mV 步长、10/20/50/100 mV/s")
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
    start = integer(number(raw["ei"]) * 1000, "起始电位 mV")
    if method == "ca":
        low, high = (integer(number(raw[k]) * 1000, "阶跃电位 mV") for k in ("el", "eh"))
        if low >= high or raw["pn"] not in ("p", "n"):
            raise ValueError("请核对 CA 上下限和方向")
        first, second = (high, low) if raw["pn"] == "p" else (low, high)
    else:
        first, second = integer(number(raw["ef"]) * 1000, "终点 mV"), start
    hold = integer(number(raw["pulse"]) * 1000, "每段毫秒")
    ms = integer(number(raw["fast"]) * 1000, "采样毫秒")
    n = integer(raw["count"], "阶跃次数")
    m = method.upper()
    # Keep the exact original plan identity when reopening old VLTs.
    if (
        start == 0
        and abs(first) in dummy.STEP_MV[m]
        and (m == "CC" or first == -second)
        and n in (1, 2)
        and hold in dummy.HOLD_MS
        and hold == 100 * ms
    ):
        return dict(method=m, width=abs(first), hold_ms=hold, segments=n, up=first > 0)
    return dict(
        method=m, start_mv=start, first_mv=first, second_mv=second, hold_ms=hold, sample_ms=ms, segments=n
    )


def step(raw):
    if raw["electrode"] != "on":
        raise ValueError("STEP 暂只核对工作电极接通的程序")
    start = integer(number(raw["ei"]) * 1000, "起始电位 mV")
    rows = str(raw["steps"]).strip().replace("，", ",").replace("：", ":").replace("\n", ",").split(",")
    parsed = [tuple(number(v) for v in line.split(":")) for line in rows]
    cfg = dict(
        method="STEP",
        levels=[integer(v * 1000, "电位 mV") for v, _ in parsed],
        durations_ms=[integer(t * 1000, "持续 ms") for _, t in parsed],
        sample_ms=integer(number(raw["dt"]) * 1000, "采样 ms"),
        cycles=integer(raw["cycles"], "循环次数"),
    )
    # Retain the original settings layout of old diagnostic records.
    p = dummy.multistep.compile_plan(dict(cfg, start_mv=start))
    return cfg if dummy.multistep.legacy(p) else p.settings()


def pulse_scan(method, raw):
    a, b = number(raw["ei"]), number(raw["ef"])
    up = a < b
    if method in ("acv", "shacv"):
        if raw["bias"] != "off":
            raise ValueError("交流直流偏置附件尚未核对")
        m = method.upper()
        start, end = integer(a * 1000, "起点 mV"), integer(b * 1000, "终点 mV")
        si, amp = integer(raw["si"], "步长 mV"), integer(raw["amp"], "交流振幅 mV")
        period = integer(number(raw["period"]) * 1000, "周期 ms")
        freq = integer(raw["freq"], "频率 Hz")
        if (
            start == -end
            and abs(start) in dummy.SPANS
            and si == 2
            and amp == 5
            and period == 200
            and freq in dummy.alternating.AVERAGES
        ):
            return dict(method=m, width=abs(start), frequency=freq, up=up)
        return dict(
            method=m,
            start_mv=start,
            end_mv=end,
            step_mv=si,
            amplitude_mv=amp,
            frequency=freq,
            period_ms=period,
        )
    if method == "dnpv" and raw["open1"] != "off":
        raise ValueError("DNPV 首段开路尚未映射")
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
        cfg["width_ms"] = integer(
            number(raw["width1" if method == "dnpv" else "width"]) * 1000, "脉宽 ms"
        )
        if method == "dnpv":
            cfg["second_ms"] = integer(number(raw["width2"]) * 1000, "第二脉宽 ms")
        cfg["sample_us"] = integer(number(raw["sample"]) * 1_000_000, "采样窗 µs")
        legacy = (
            cfg["width_ms"] == cfg.get("second_ms", 50) == 50
            and cfg["sample_us"] == 16700
            and period_ms in dummy.pulses.PERIODS[cfg["method"]]
        )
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
        if number(raw["incr"]) != 0 or number(raw["ef"]) != number(raw["e3"]):
            raise ValueError("TPA 第三段仅支持固定电位，不扫掠终点")
        potentials = ("e1", "e2", "e3")
        durations = ("t1", "t2", "t3")
    else:
        potentials = ("clean", "e1", "e2")
        durations = ("cleanT", "t1", "t2")
        if method == "ddpa":
            if raw["open2"] != "off":
                raise ValueError("DDPA 第二清洗段不支持开路")
            potentials += ("clean2", "e3", "e4")
            durations += ("cleanT2", "t3", "t4")
    phases = [integer(number(raw[k]) * 1000, "阶段电位 mV") for k in potentials]
    times = [integer(number(raw[k]) * 1000, "阶段 ms") for k in durations]
    cycles = integer(raw["repeat"], "重复次数")
    k = method.upper()
    legacy = dummy.amperometric
    width, up = abs(phases[1]), phases[1] > 0
    if (
        width in legacy.WIDTHS
        and tuple(phases) == legacy.levels(k, width, up)
        and len(set(times)) == 1
        and times[0] in legacy.HOLD_MS
        and cycles in legacy.REPEATS
    ):
        return dict(method=k, width=width, phase_ms=times[0], cycles=cycles, up=up)
    return dict(method=k, levels_mv=phases, times_ms=times, cycles=cycles)


def complex_inner(method, raw):
    if method == "ipad":
        cfg = dict(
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
        if (
            any(abs(v) > dummy.integrated.MAX_MV for v in cfg["levels"])
            or sum(cfg["durations_ms"]) * cfg["cycles"] > dummy.integrated.MAX_MS
        ):
            cfg["phase_mv"] = cfg.pop("levels")
        return cfg
    if method == "ssf":
        start = integer(number(raw["ei"]) * 1000, "SSF 起始电位 mV")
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
        cfg = dict(
            method="SSF",
            pairs=pairs,
            sample_ms=integer(number(raw["dt"]) * 1000, "采样间隔 ms"),
            increment=integer(raw["si"], "扫描增量 mV"),
        )
        if not start:
            # Keep the original plan schema for existing saved records.
            try:
                dummy.sweep_step.resolve(cfg)
            except ValueError:
                pass
            else:
                return cfg
        return dict(cfg, start_mv=start)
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
