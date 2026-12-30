"""Route editor settings to previously checked acquisition profiles.

The adapter does not create packets or widen an instrument driver. Every
parameter must be represented by the existing isolated, resistor or WE1
program, or explicitly described as a non-controlling analysis threshold.
"""

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from voltlab.acquisition import dummy, noise_input, ocpt_run, we1_check
from voltlab.desktop.controllers import capture
from voltlab.desktop.controllers import planned_capture_targets as targets
from voltlab.experiments import remaining_capture
from voltlab.experiments.methods import METHODS
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.experiments.station import (
    resolve_drive,
    resolve_modulation,
    resolve_phases,
    validate,
)

PULSE_SCAN = frozenset(("dpv", "npv", "dnpv", "swv", "acv", "shacv"))
PULSE_TIMED = frozenset(("dpa", "ddpa", "tpa"))
WE1 = frozenset(("cp", "cpcr", "istep", "hmv", "psa"))
SUPPORTED = (
    frozenset(
        (
            "it",
            "cv",
            "lsv",
            "scv",
            "tafel",
            "ca",
            "cc",
            "step",
            "eis",
            "impe",
            "ocp",
            "ecn",
            "ipad",
            "ssf",
            "ftacv",
            "be",
        )
    )
    | PULSE_SCAN
    | PULSE_TIMED
    | WE1
)
DETACHED = frozenset(("ocp", "ecn"))


def number(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("台架参数需要有效数字") from None
    if not result.is_finite():
        raise ValueError("台架参数需要有限数字")
    return result


def integer(value, name):
    n = number(value)
    if n != n.to_integral_value():
        raise ValueError(f"{name}须为整数，不自动取整")
    return int(n)


def scope(method):
    if method in DETACHED:
        return "detached-input-only"
    if method in WE1:
        return "we1-dummy-only"
    return "internal-resistor-only"


def timed(raw, summary):
    duration, interval = number(raw["duration"]), number(raw["dt"])
    points = summary["samples"]
    if not isinstance(points, int) or duration != interval * points:
        raise ValueError("时长必须为采样间隔的整数倍；不自动更改时长")
    return dict(interval=float(interval), points=points)


def fixed_common(raw):
    if (
        "qt" in raw
        and number(raw["qt"]) != 0
        or "sens" in raw
        and number(raw["sens"]) != Decimal("0.0001")
        or "aux" in raw
        and raw["aux"] != "off"
        or "auto" in raw
        and raw["auto"] != "off"
    ):
        raise ValueError("台架仅支持静置 0 s、固定灵敏度 1e-4 A/V、辅助输入和自动量程关闭")


def symmetric(a, b, allowed):
    if a != -b or abs(a) * 1000 not in allowed:
        raise ValueError("原始起止电位须对称且在已核对的幅值范围内")
    return int(abs(a) * 1000)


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
    width = symmetric(a, b, dummy.pulses.LIMITS)
    if number(raw["si"]) != 1:
        raise ValueError("内阻脉冲伏安仅支持 1 mV 电位间隔")
    if method in ("dpv", "dnpv", "swv") and number(raw["amp"]) != 5:
        raise ValueError("内阻脉冲伏安仅支持 5 mV 激励，不改变脉冲方向")
    if method == "swv":
        f = number(raw["freq"])
        if f not in (5, 10, 20):
            raise ValueError("SWV 内阻仅支持 5、10、20 Hz")
        period_ms = int(1000 / f)
    else:
        widths = ("width1", "width2") if method == "dnpv" else ("width",)
        if (
            any(number(raw[k]) != Decimal("0.05") for k in widths)
            or number(raw["sample"]) != Decimal("0.0167")
            or method == "dnpv"
            and raw["open1"] != "off"
        ):
            raise ValueError("内阻脉冲仅支持 50 ms 脉冲、16.7 ms 采样窗，DNPV 首段不开放电极")
        period_ms = integer(number(raw["period"]) * 1000, "周期 ms")
    return dict(method=method.upper(), width=width, period_ms=period_ms, up=up)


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


def we1_extra(method, row, raw, summary):
    if method == "hmv":
        stop = number(raw["ef"])
        if (
            number(raw["ei"]) != 0
            or abs(stop) != Decimal("0.012")
            or number(raw["si"]) != 1
            or number(raw["rpm"]) != 0
            or number(raw["modulation"]) != 0
            or number(raw["modfreq"]) != 2
            or number(raw["cycles"]) != 1
        ):
            raise ValueError("HMV 仅支持已有 WE1 零转速、零调制、0 至 ±12mV、12点程序")
        reverse = stop < 0
        native = we1_check.program("HMV", reverse=reverse)
        ideal = resolve_modulation(row)
        if ideal != native.native or native.count != summary["samples"]:
            raise ValueError("HMV 方案与已有零转速程序不一致")
        config = we1_check.selection("HMV", reverse=reverse, rde_disconnected=True)
        return dict(we1=config, interval=native.interval, points=native.count)
    if (
        number(raw["el"]) != Decimal("-0.05")
        or number(raw["eh"]) != Decimal("0.05")
        or number(raw["dt"]) != Decimal("0.02")
    ):
        raise ValueError("WE1 恒流检查只支持 ±50 mV 限位、20 ms 采样")
    if method == "cpcr":
        end = number(raw["final"])
        if (
            number(raw["current"]) != 0
            or abs(end) != Decimal("0.01")
            or number(raw["rate"]) != Decimal("0.005")
        ):
            raise ValueError("CPCR 只支持 0 至 ±10 µA、5 µA/s 的已有 WE1 固定程序")
        reverse = end < 0
    else:
        text = str(raw["currents"]).strip().replace("，", ",").replace("：", ":").replace("\n", ",")
        rows = [tuple(number(v) for v in part.split(":")) for part in text.split(",")]
        first = rows[0][0]
        if (
            abs(first) != Decimal("0.01")
            or rows != [(first, Decimal("0.5")), (-first, Decimal("0.5")), (Decimal(0), Decimal("0.5"))]
            or number(raw["cycles"]) != 1
            or raw["controlRange"] != "shared"
        ):
            raise ValueError("ISTEP 只支持 ±10µA、反向、零，各0.5s、共用量程的一轮 WE1 固定序列")
        reverse = first < 0
    native = we1_check.program(method.upper(), reverse=reverse)
    ideal = resolve_drive(row)
    # In CPCR the existing WE1 device boundary deliberately translates the
    # signed planner current with anodic=False; compare count and semantic
    # values rather than incorrectly equating the opposite polarity packets.
    if native.count != ideal.count or native.count != summary["samples"]:
        raise ValueError("恒流计划时序与已核对 WE1 固定程序不一致")
    config = we1_check.selection(method.upper(), reverse=reverse)
    return dict(we1=config, interval=0.02, points=native.count)


def impedance(method, raw):
    if raw["bias"] != "off" or number(raw["amp"]) != 5:
        raise ValueError("内阻阻抗仅支持关闭直流偏置附件、5 mV 正弦激励")
    if method == "eis":
        if (
            number(raw["ei"]) != 0
            or raw["impedance"] != "ft"
            or any(number(raw[k]) != 1 for k in ("avgHigh", "avgLow", "n1", "n2", "n3", "n4", "n5"))
        ):
            raise ValueError("IMP 内阻仅支持 0 V、原厂傅里叶高频路径及已核对的平均数/低频周期默认值")
        high, low, ppd = number(raw["high"]), number(raw["low"]), integer(raw["ppd"], "每十倍频点数")
        if (low, high, ppd) not in dummy.frequency.BANDS and (
            float(low),
            float(high),
            ppd,
        ) not in dummy.frequency.BANDS:
            raise ValueError("请核对已验证的阻抗频段和密度")
        return dict(
            method="IMP",
            low=float(low) if low == Decimal("0.1") else integer(low, "低频"),
            high=integer(high, "高频"),
            density=ppd,
        )
    a, b = number(raw["ei"]), number(raw["ef"])
    symmetric(a, b, (10,))
    if number(raw["zcycles"]) != 1:
        raise ValueError("IMPE 内阻仅支持已核对的单窗路径")
    return dict(
        method="IMPE",
        frequency=integer(raw["freq"], "频率"),
        step_mv=integer(raw["si"], "电位间隔"),
        up=a < b,
    )


def resolve(row):
    if (
        isinstance(row, dict)
        and isinstance(row.get("tech"), str)
        and row["tech"] in remaining_capture.HELD
    ):
        raise ValueError(remaining_capture.HELD[row["tech"]])
    if not isinstance(row, dict) or row.get("tech") not in SUPPORTED:
        raise ValueError("当前方法尚未接入按方案采集；不会替代运行其他检查")
    if row.get("macro") is not None or row.get("legacyFields") is not None or row.get("waitBefore"):
        raise ValueError("请先使用已复核的单项实验设计，不运行宏或人工等待序列")
    if set(row) - {
        "version",
        "name",
        "tech",
        "basis",
        "ref",
        "area",
        "currentBasis",
        "fields",
        "waitBefore",
    }:
        raise ValueError("方案包含当前入口未支持的参数")
    if str(row.get("area", "")).strip() or row.get("currentBasis", "absolute") != "absolute":
        raise ValueError("台架不是样品，请勿设置电极面积或电流密度")
    method = row["tech"]
    fields = row.get("fields")
    if not isinstance(fields, dict) or set(fields) != set(METHODS[method][1]):
        raise ValueError("方案参数不完整或含额外参数，请重新核对")
    summary = validate([row])[0]
    raw = compile_operating_plan(row)["operationalPlan"]["fields"]
    fixed_common(raw)
    if method == "be":
        raise ValueError("BE 截止仅通过独立外接 WE1 审核入口，禁止改走固定诊断")
    if method == "psa":
        return remaining_capture.psa(row, raw), raw
    if method in WE1 - {"cp"}:
        return we1_extra(method, row, raw, summary), raw
    if method == "cp":
        segments = integer(raw["segments"], "恒流段数")
        reverse = raw["initial"] == "a"
        if (
            number(raw["current"]) != Decimal("-0.01")
            or number(raw["anodic"]) != Decimal("0.01")
            or any(number(raw[k]) != Decimal("0.5") for k in ("cathTime", "anTime"))
            or number(raw["dt"]) != Decimal("0.02")
            or number(raw["el"]) != Decimal("-0.05")
            or number(raw["eh"]) != Decimal("0.05")
            or number(raw["lowT"]) != 0
            or number(raw["highT"]) != 0
            or raw["switch"] != "time"
            or raw["controlRange"] != "shared"
        ):
            raise ValueError(
                "CP 仅支持已有 WE1 阴极 −10 µA、阳极 +10 µA、每段 0.5 s、20 ms、±50 mV 限位、无保持的共用量程时间优先程序"
            )
        config = we1_check.selection("CP", reverse=reverse, cp_segments=segments)
        native = we1_check.program("CP", reverse=reverse, cp_segments=segments)
        # The public design is oxidation-positive. The original 22.02
        # driver's legacy CP field sign is the opposite physical polarity.
        # Compare only with the translated wire-facing model; the original
        # record and user-facing audit retain the signed physical currents.
        driver_row = dict(row, basis="raw", fields=dict(raw, current="0.01", anodic="-0.01"))
        ideal, n = resolve_phases(driver_row)
        if ideal != native or n != native.voltage_count or n != summary["samples"]:
            raise ValueError("CP 参数与已核对的 WE1 固定时序不符")
        return dict(we1=config, interval=0.02, points=n), raw
    if method in DETACHED:
        payload = timed(raw, summary)
        if method == "ecn":
            if raw["signal"] != "i" or raw["gain"] != "1":
                raise ValueError("ECN 断夹仅支持电流通道与单位电位增益，不采电压或双通道")
            noise_input.resolve(True, None, payload["interval"], payload["points"])
            payload["noiseCurrent"] = True
        else:
            ocpt_run.plan(payload["interval"], payload["points"])
        return payload, raw
    if method == "it":
        if str(raw["charge"]).strip() or raw["scales"] != "1":
            raise ValueError("内置电阻暂不支持电量截止或多显示量程")
        mv = number(raw["ei"]) * 1000
        if mv not in dummy.LEVELS:
            raise ValueError("内置电阻只支持 -10、-5、0、5、10 mV 原始电位")
        payload = dict(timed(raw, summary), internal=dict(method="i-t", mv=int(mv)))
    else:
        inner = (
            scan(method, raw)
            if method in ("cv", "lsv", "scv", "tafel")
            else chrono(method, raw)
            if method in ("ca", "cc")
            else step(raw)
            if method == "step"
            else pulse_scan(method, raw)
            if method in PULSE_SCAN
            else pulse_timed(method, raw)
            if method in PULSE_TIMED
            else complex_inner(method, raw)
            if method in ("ipad", "ssf", "ftacv")
            else impedance(method, raw)
        )
        payload = dict(internal=inner)
    checked = dummy.resolve(payload["internal"], payload.get("interval"), payload.get("points"))
    # IMP's nominal frequency grid is actually quantized by the existing
    # frequency synthesizer. The reviewed grid is shown separately, including
    # its actual point count; unlike an unrepresented control setting this is
    # a documented implementation detail of the selected exact band.
    if method != "eis" and checked.count != summary["samples"]:
        raise ValueError("方案点数与已核对的采集程序不一致，未启动")
    return dict(payload, interval=checked.interval, points=checked.count), raw


def details(row, checked):
    if row["tech"] == "be":
        return dict(ending=checked["ending"], endpointGuardPoints=checked["endpointGuardPoints"],
                    endpointGuardSeconds=checked["endpointGuardSeconds"])
    if row["tech"] == "psa":
        return remaining_capture.psa_details(row)
    if row["tech"] == "eis":
        p = dummy.resolve(checked["internal"], checked["interval"], checked["points"])
        return dict(
            nominalPoints=validate([row])[0]["samples"],
            frequencyHz=list(p.positions()),
            synthesizedHz=[t.synthesized for t in p.tones],
        )
    if row["tech"] == "ssf":
        p = dummy.resolve(checked["internal"], checked["interval"], checked["points"])
        return dict(
            segmentCount=len({z.segment for z in p.positions}),
            durationSeconds=p.duration,
            intervalsMs=sorted({z.interval_ms for z in p.positions}),
        )
    return {}


def acquisition_targets(_api, _cmd, p):
    if not isinstance(p, dict) or set(p) != {"method"} or not isinstance(p["method"], str):
        raise ValueError("请核对采集方法")
    method = p["method"]
    if method in remaining_capture.HELD:
        raise ValueError(remaining_capture.HELD[method])
    if method not in SUPPORTED:
        raise ValueError("当前方法尚未接入按方案采集")
    if method == "psa":
        # The programmable external backend only represents its own verified methods.
        # A new availability flag must not silently substitute it for tagged, variable-length PSA.
        return ["we1-dummy-only"]
    existing = scope(method)
    if not targets.available(method):
        if method == "be":
            raise ValueError("BE 截止采集入口暂不可用")
        return [existing]
    # The updated fixed CP path uses the physical signed input; use its
    # independently checked WE1 driver when present, not a duplicate legacy
    # resolver. CV/LSV/i-t can use either fixture, chosen explicitly.
    return [targets.EXTERNAL] if method in ("cp", "be") else [existing, targets.EXTERNAL]


def review(api, _cmd, p, *, queue_owner=None):
    api._capture.plan_offer = None
    capture._idle(api)
    if queue_owner is None:
        api._batch.ensure_idle()
    elif (
        queue_owner is not api._batch.group
        or not queue_owner.get("deviceQueue")
        or queue_owner.get("state") != "running"
        or api._batch.current is not None
    ):
        raise ValueError("当前设备序列未取得本项审核资格")
    if api._capture.pending or api._history_of is not None:
        raise ValueError("请在空闲采集窗口核对方案")
    if not isinstance(p, dict) or set(p) - {"row", "scope"} or "row" not in p:
        raise ValueError("请选择一个实验方案")
    row = deepcopy(p["row"])
    if not isinstance(row, dict):
        raise ValueError("请选择一个实验方案")
    choices = acquisition_targets(api, None, {"method": row.get("tech")})
    selected = p.get("scope", choices[0])
    if selected not in choices:
        raise ValueError("请选择当前方法已有驱动的台架接线，不自动切换")
    token = uuid4().hex
    if selected == targets.EXTERNAL:
        checked, raw, backend_token = targets.review(api, row)
        # Store the inner one-use token separately and never expose it to
        # the browser. The actual driver revalidates its own reviewed row.
        api._capture.plan_offer = token, row, checked, raw, selected, backend_token
        return deepcopy(dict(token=token, row=row, raw=raw, program=checked, scope=selected,
                             coordinateAudit=compile_operating_plan(row),
                             **(details(row, checked) if row["tech"] == "be" else {})))
    checked, raw = resolve(row)
    api._capture.plan_offer = token, row, checked, raw, selected, None
    return deepcopy(
        dict(
            token=token,
            row=row,
            raw=raw,
            program=checked,
            scope=selected,
            coordinateAudit=compile_operating_plan(row),
            **details(row, checked),
        )
    )


def start(api, _cmd, p):
    try:
        return _start(api, p)
    finally:
        # Even a rejected bridge start consumes both the outer and hidden
        # Windows tokens. Never leave a second path to the reviewed request.
        if hasattr(api._capture, "we1_review"):
            api._capture.we1_review = None


def _start(api, p):
    offer, api._capture.plan_offer = api._capture.plan_offer, None
    if (
        not isinstance(p, dict)
        or set(p)
        - {
            "token",
            "port",
            "confirmed",
            "paper",
            "scope",
            "acceptNativeFrequencyGrid",
            "acceptAlertOnly",
            "acceptRdeDisconnected",
            "acceptVariableEndpoint",
        }
        or not {"token", "port", "confirmed", "paper"} <= p.keys()
        or not offer
        or p["token"] != offer[0]
        or p["confirmed"] is not True
        or not isinstance(p["paper"], dict)
    ):
        raise ValueError("请重新核对方案、端口和接线条件")
    _, row, checked, raw, expected, backend_token = offer
    # Keep the original internal-only callers compatible, but never infer
    # external/detached confirmation from a missing or mismatched scope.
    if p.get("scope", "internal-resistor-only") != expected:
        raise ValueError("方案、采集程序或接线确认已变化，请重新核对")
    if expected != targets.EXTERNAL and resolve(row) != (checked, raw):
        raise ValueError("方案与采集程序已变化，请重新核对")
    if (
        p.get("acceptNativeFrequencyGrid", False) is not (row["tech"] == "eis")
        or p.get("acceptAlertOnly", False) is not (row["tech"] == "ocp")
        or p.get("acceptRdeDisconnected", False) is not (row["tech"] == "hmv")
        or p.get("acceptVariableEndpoint", False) is not (row["tech"] in ("psa", "be"))
    ):
        raise ValueError("请核对本方法专属确认：频率格、开路限值提醒、RDE 空置或 PSA 设备可变终点")
    context = dict(row=row, raw=raw, program=checked, scope=expected,
                   coordinateAudit=compile_operating_plan(row), **details(row, checked))
    if expected == targets.EXTERNAL:
        return targets.start(api, row, backend_token, p["port"], p["paper"], plan_context=context)
    if expected == "we1-dummy-only":
        cfg = checked["we1"]
        return capture.we1(
            api,
            "instrumentWe1Start",
            dict(
                target="local",
                port=p["port"],
                we1Connected=True,
                method=cfg["method"],
                reverse=cfg["reverse"],
                cpSegments=cfg["cp_segments"],
                rdeDisconnected=cfg["rde_disconnected"],
                options={"paper": p["paper"]},
            ),
            plan_context=context,
        )
    return capture.bench(
        api,
        "instrumentStart",
        dict(checked, target="local", port=p["port"], confirmed=True, options={"paper": p["paper"]}),
        plan_context=context,
    )


COMMANDS = {
    "instrumentPlanTargets": acquisition_targets,
    "instrumentPlanReview": review,
    "instrumentPlanStart": start,
}
