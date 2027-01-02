"""Shared bounded impedance parameter mapping; no packet encoding or UI."""

from decimal import Decimal, InvalidOperation

from voltlab.acquisition import dummy, external_impedance
from voltlab.acquisition.checks import fft_clock, fixed_fft, fixed_phase
from voltlab.data import impedance_bands as bands

from .methods import acquisition_fields
from .operating_plan import compile_operating_plan
from .station import validate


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


def fixed_common(raw, *, allow_auto=False, allow_fixed_impedance=False):
    if (
        "qt" in raw
        and number(raw["qt"]) != 0
        or "sens" in raw
        and not allow_fixed_impedance and number(raw["sens"]) != Decimal("0.0001")
        or "aux" in raw
        and raw["aux"] != "off"
        or "auto" in raw
        and raw["auto"] != "off" and not (allow_auto and raw["auto"] == "on")
    ):
        raise ValueError("台架仅支持静置 0 s、固定灵敏度 1e-4 A/V、辅助输入和自动量程关闭")


def symmetric(a, b, allowed):
    if a != -b or abs(a) * 1000 not in allowed:
        raise ValueError("原始起止电位须对称且在已核对的幅值范围内")
    return int(abs(a) * 1000)


def numeric_mv(value):
    """Keep fractional mV from RHE conversion until the native float32 operation."""
    return int(value) if value == value.to_integral_value() else float(value)


def impedance(method, raw, *, external=False, sample=False):
    amplitude = number(raw["amp"])
    automatic = raw.get("auto", "off") == "on"
    fixed = method in ("impe", "impt")
    custom = False
    if external and method == "eis":
        low, high = number(raw["low"]), number(raw["high"])
        ppd = bands.parse("ppd", raw["ppd"]) if sample else integer(raw["ppd"], "每十倍频点数")
        if sample:
            if high > 1_000_000 or low > 100_000:
                raise ValueError("IMP 傅里叶扫频起点最高 1 MHz，终点最高 100 kHz。未按较低频率代测。")
            custom = dummy.frequency.supports_grid(float(low), float(high), ppd)
        elif low >= 100:
            custom = fft_clock.supports_sweep(
                integer(low, "低频"), integer(high, "高频"), ppd, automatic=automatic
            )
    if automatic and not (custom or fixed and external):
        if sample and external and method == "eis":
            raise ValueError("请核对扫频上下限和每十倍频程点数")
        raise ValueError("自动选档支持外接定频 FFT 和 100 至 1000 Hz 内的单频段交织扫频")
    phase = None
    if fixed:
        hz = numeric_mv(number(raw["freq"])) if sample and external else integer(raw["freq"], "频率")
        if sample and external:
            if fixed_phase.integrated(hz):
                phase = fixed_phase.Settings(
                    hz, integer(raw["zcycles"], "低频周期数"), integer(raw.get("lineHz", "50"), "工频")
                )
                phase.clock(4)
            else:
                fixed_fft.receiver(method.upper(), hz)
        elif external and not fft_clock.supported(hz):
            raise ValueError("外接定频 FFT 请使用 1001 至 9999 Hz 的整数频率")
    minimum = Decimal("0.1") if sample and method == "impt" else 1
    variable_ac = (amplitude == 2 and custom) or (external and fixed and minimum <= amplitude <= 1500)
    if sample and external and method == "eis":
        if not Decimal("0.01") <= amplitude <= 700:
            raise ValueError("IMP 交流有效值应在 0.01 至 700 mV 之间")
        variable_ac = True
    if sample and external:
        from voltlab.acquisition.checks.impedance_bias import MODES

        if raw["bias"] not in MODES:
            raise ValueError("请按接收频段设置直流电流偏置，旧按量程选项只供模拟")
        if method in ("impe", "impt") and not minimum <= amplitude <= 1500:
            raise ValueError(f"定频阻抗交流幅值限 {minimum} 至 1500 mV")
    if (raw["bias"] != "off" and not (sample and external)) or (amplitude != 5 and not variable_ac):
        if external and method in ("impe", "impt"):
            raise ValueError(f"外接定频阻抗要求关闭直流电流偏置，交流幅值限 {minimum} 至 1500 mV")
        if custom:
            raise ValueError("此频段要求关闭直流电流偏置，交流幅值可选 2 或 5 mV")
        raise ValueError("阻抗要求关闭直流电流偏置、5 mV 正弦激励")
    options = dict(amplitude_mv=numeric_mv(amplitude)) if amplitude != 5 else {}
    if fixed and external:
        allowed = range(1, 13) if sample else range(3, 7)
        code = {Decimal(10) ** -k: k for k in allowed}.get(number(raw["sens"]))
        if code is None:
            raise ValueError(
                f"定频 FFT 灵敏度须选 1e-{allowed.start} 至 1e-{allowed.stop - 1} A/V 的整十倍档位"
            )
        if automatic and code != 4:
            raise ValueError("定频自动量程从 1e-4 A/V 开始，不能同时指定其他起始档")
        if code != 4:
            options["range_code"] = code
    if phase:
        options["phase"] = phase
    if automatic:
        options["automatic"] = True
    start = numeric_mv(number(raw["ei"]) * 1000)
    if method in ("eis", "impt") and start:
        if not external:
            raise ValueError("内阻路径仅核对了 0 V 起点")
        options["dc_mv"] = start
    if method == "eis":
        if raw["impedance"] != "ft":
            raise ValueError("IMP 目前支持傅里叶高频路径，单频和恒流模式尚未接入")
        if not (sample and external) and any(
            number(raw[k]) != 1 for k in ("avgHigh", "avgLow", "n1", "n2", "n3", "n4", "n5")
        ):
            raise ValueError("台架 IMP 仅核对了单次平均、单周期设置")
        if sample and external:
            return dict(method="IMP", low=numeric_mv(low), high=numeric_mv(high), density=ppd, **options)
        high, low, ppd = number(raw["high"]), number(raw["low"]), integer(raw["ppd"], "每十倍频点数")
        if (
            not custom
            and (low, high, ppd) not in dummy.frequency.BANDS
            and (
                float(low),
                float(high),
                ppd,
            )
            not in dummy.frequency.BANDS
        ):
            raise ValueError("请核对已验证的阻抗频段和密度")
        return dict(
            method="IMP",
            low=float(low) if low == Decimal("0.1") else integer(low, "低频"),
            high=integer(high, "高频"),
            density=ppd, **options,
        )
    if method == "impt":
        if not external or phase is None and number(raw["zcycles"]) != 1:
            raise ValueError("IMPT 定时仅核对了外接单周期固定 FFT 路径")
        spacing, duration = number(raw["zdt"]) * 1000, number(raw["duration"]) * 1000
        if spacing != spacing.to_integral_value() or duration != duration.to_integral_value():
            raise ValueError("IMPT 定时参数精度超出已核对域")
        return dict(method="IMPT", frequency=hz, spacing_ms=int(spacing), duration_ms=int(duration), **options)
    a, b = number(raw["ei"]), number(raw["ef"])
    step = numeric_mv(number(raw["si"]))
    if not external:
        symmetric(a, b, (10,))
        step = integer(step, "电位间隔")
    elif a != -b or abs(start) != 10 or step not in dummy.spectral.STEPS:
        options.update(start_mv=start, end_mv=numeric_mv(b * 1000))
    if phase is None and number(raw["zcycles"]) != 1:
        raise ValueError("IMPE 仅核对了单周期路径")
    return dict(
        method="IMPE",
        frequency=hz,
        step_mv=step,
        up=a < b,
        **options,
    )


def resolve_external(row):
    """The external backend accepts only the exact raw-reference editor row."""
    if (
        type(row) is not dict
        or row.get("tech") not in ("eis", "impe", "impt")
        or row.get("basis") != "raw"
        or row.get("version", 2) != 2
        or row.get("waitBefore")
        or row.keys() - {"version", "name", "tech", "basis", "ref", "area", "currentBasis", "fields", "waitBefore"}
        or str(row.get("area", "")).strip()
        or row.get("currentBasis", "absolute") != "absolute"
    ):
        raise ValueError("外接 WE1 阻抗要求单条原始参比计划，无样品面积或等待")
    method = row["tech"]
    fields = row.get("fields")
    if type(fields) is not dict or fields.keys() != acquisition_fields(method, fields):
        raise ValueError("外接阻抗实验参数不完整或含额外参数")
    summary = validate([row])[0]
    raw = compile_operating_plan(row)["operationalPlan"]["fields"]
    fixed_common(raw, allow_auto=True, allow_fixed_impedance=method in ("impe", "impt"))
    config = impedance(method, raw, external=True)
    plan = external_impedance.resolve(config)
    if method == "impe" and plan.count != summary["samples"]:
        raise ValueError("外接阻抗方案点数与已核对采集不符")
    details = (dict(nominalPoints=summary["samples"], frequencyHz=list(plan.positions()),
                    synthesizedHz=[t.synthesized for t in plan.tones]) if method == "eis" else {})
    if method == "impt":
        details = dict(ending="native-timed-window", endpointGuardPoints=plan.count,
                       endpointGuardSeconds=plan.elapsed_ms / 1000,
                       durationSeconds=plan.duration_ms / 1000, spacingSeconds=plan.spacing_ms / 1000,
                       nominalPoints=summary["samples"])
    return config, dict(
        inputPlan=row, method=plan.method, rawFields=raw, samples=plan.count,
        intervalS=plan.interval, load="WE1", target="local", sampleAllowed=False,
        impedanceProgram=config, durationS=None, **details,
    )


def review_program(review):
    """Same immutable bridge shape for the direct and common editor backends."""
    program = dict(we1=dict(method=review["method"]), externalImpedance=review["impedanceProgram"],
                   points=review["samples"], interval=review["intervalS"])
    if review["method"] == "IMPT":
        program.update(points=None, **{k: review[k] for k in (
            "ending", "endpointGuardPoints", "endpointGuardSeconds",
            "durationSeconds", "spacingSeconds", "nominalPoints"
        )})
    return program
