"""Current-controlled experiments. Resolve geometry before applying a connection envelope."""

from decimal import Decimal
from hashlib import sha256

from .current_design import interval_factor, interval_label
from .native_program import current

METHODS = frozenset(("cp", "cpcr", "istep"))


def digital_ma(code, output):
    """Nominal signed electrode current from the drive word, not a measurement."""
    return -(output - 32768) * 0.1 / (10.1 if code == 1 else 10**code)


def _levels(plan):
    if plan.method == "CP":
        for side in range(2):
            if plan.segments > 1 or side == int(plan.first == "a"):
                yield -(plan.cathodic, plan.anodic)[side], plan.codes[side], plan.outputs[side]
    elif plan.method == "ISTEP":
        for step in plan.steps:
            if step.count:
                yield step.ma, step.code, step.output
    else:
        delta = int.from_bytes(plan.increment.to_bytes(4, "little"), "little", signed=True)
        stop = plan.initial + delta * plan.count / 65536
        if not 0 <= stop < 65536:
            raise ValueError("斜坡数字终点超过控制字范围")
        yield plan.start_ma, plan.code, plan.initial
        yield plan.end_ma, plan.code, stop


def resolve(audit):
    raw = audit["operationalPlan"]
    f = raw["fields"]
    p = current(raw)
    t = p.timing
    cp = p.method == "CP"
    holds = p.current_count if cp else 0
    variable = cp and not p.timed
    if not 2 <= t.count <= 5_000_000 or cp and p.voltage_count < 2:
        raise ValueError("本机电位记录需至少两个电位点，单流最多 5,000,000 次转换")
    factor = interval_factor(f["dt"], t.interval)
    dt = Decimal(str(f["dt"])) * factor
    if factor > 1 and f.get("clockPolicy", "exact") != "native":
        actual = interval_label(int(dt * 1_000_000))
        raise ValueError(f"原厂计数器需要延长采样间隔至 {actual}，请修改间隔或明确选择按原厂倍增")
    # The present direct USB reader does not implement a deferred fast-buffer upload.
    width = p.frame_width if cp else max(t.mode, 2)
    if width * 10 > 115200 * t.interval:
        raise ValueError("该采样率需要快速缓存传输，当前逐点 USB 通路带宽不足")
    if not variable and audit["nominalPoints"] is not None and audit["nominalPoints"] != t.count:
        raise ValueError("计划点数与恒流程序不符")
    if cp:
        if not p.shared and p.primary_mode <= 2:
            raise ValueError("此时钟强制共用量程，不能执行分段切档")
        for j, key in enumerate(("cathTime", "anTime", "lowT", "highT")):
            if p.segments > 1 or j % 2 == int(p.first == "a"):
                if Decimal(str(f[key])) != dt * p.counts[j]:
                    raise ValueError(f"{key} 不能按原采样间隔精确执行，未截短")
    if p.method == "ISTEP":
        if any(Decimal(str(s.ms)) != dt * s.count * 1000 for s in p.steps):
            raise ValueError("阶跃时长必须可由当前间隔完整采样，不会跳过短阶跃")
    if p.method == "CPCR":
        difference = abs(Decimal(str(f["final"])) - Decimal(str(f["current"])))
        if difference != t.count * dt * Decimal(str(f["rate"])):
            raise ValueError("当前斜坡末点不在完整采样周期上，不自动截短")
    levels = []
    for ma, code, word in _levels(p):
        actual = digital_ma(code, word)
        if ma and ma * actual <= 0:
            raise ValueError("所选量程下非零电流被编码为零或方向改变")
        if not ma and actual and p.method != "CPCR":
            raise ValueError("零电流设定与控制字不符")
        levels.append(dict(requestedMA=ma, rangeCode=code, digitalMA=actual))
    peak = max(max(abs(v["requestedMA"]), abs(v["digitalMA"])) for v in levels)
    return (
        p,
        dict(
            method=p.method,
            control="current",
            mode=t.mode,
            interval=t.interval,
            **(dict(requestedInterval=float(f["dt"]), intervalFactor=factor) if factor > 1 else {}),
            points=t.count,
            voltagePoints=t.count - holds,
            holdPoints=holds,
            variable=variable,
            chargeLimitC=None,
            automatic=False,
            levels=levels,
            peakMA=peak,
            lowV=float(f["el"]),
            highV=float(f["eh"]),
            setupSha256=sha256(b"".join(q for q, _ in p.setup)).hexdigest(),
            hardwareVerified=False,
            requiresDeviceRatio=bool(holds),
            **(
                dict(controlCurrent=True)
                if cp and p.control_current
                else dict(auxiliaryVoltage=True)
                if cp and p.auxiliary
                else {}
            ),
        ),
        audit,
    )


def checked(program, envelope):
    if not envelope["minPotentialV"] <= program["lowV"] < program["highV"] <= envelope["maxPotentialV"]:
        raise ValueError("恒流换向或保护电位超出已核准的实际参比电位范围")
    if program["peakMA"] / 1000 >= envelope["maxCurrentA"]:
        raise ValueError("恒流设定或编码后的电流达到已核准的电流上限")
    return envelope
