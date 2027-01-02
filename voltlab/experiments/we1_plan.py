"""Resolve a single desktop row to the bounded external passive load, never a sample."""

import json
from copy import deepcopy
from decimal import Decimal, InvalidOperation

from voltlab.acquisition import we1_check
from voltlab.acquisition.checks import be_endpoint, it_endpoint, we1_cp, we1_range, we1_scan

from . import we1_current
from .methods import METHODS, acquisition_fields
from .sample_plan import compile_sample_plan
from .station import resolve_trial, validate

TECH = {"cv": "CV", "lsv": "LSV", "it": "i-t", "cp": "CP", "be": "BE", "cpcr": "CPCR", "istep": "ISTEP"}
KEYS = {"version", "name", "tech", "ref", "area", "fields", "basis", "currentBasis"}


def fingerprint(review):
    return json.dumps(review, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _exact(fields, key, value):
    try:
        return Decimal(str(fields[key])) == Decimal(str(value))
    except (KeyError, InvalidOperation):
        return False


def resolve_record(row):
    """Rebuild a stored plan without exposing an acknowledgement-free HMV/PSA start."""
    if not isinstance(row, dict) or row.get("tech") not in ("hmv", "psa"):
        return resolve(row)
    from . import remaining_capture

    method = row["tech"]
    if (
        row.keys() - KEYS
        or row.get("version", 2) != 2
        or row.get("basis") != "raw"
        or row.get("currentBasis", "absolute") != "absolute"
        or str(row.get("area", "")).strip()
        or not isinstance(row.get("fields"), dict)
        or set(row["fields"]) != set(METHODS[method][1])
    ):
        raise ValueError("HMV/PSA 回读需要完整原始参比方案")
    row = deepcopy(row)
    validate([row])
    build = remaining_capture.hmv if method == "hmv" else remaining_capture.psa
    config = build(row, row["fields"])["we1"]
    return config, dict(inputPlan=row, method=config["method"], rawFields=row["fields"])


def resolve(row):
    """Freeze explicit raw inputs. Never infer a passive load from the potential."""
    if type(row) is not dict or type(row.get("tech")) is not str or row["tech"] not in TECH:
        raise ValueError("WE1 参数采集支持 CV、LSV、i-t、CP、CPCR、ISTEP 与限定 BE 截止")
    if row.keys() - KEYS or row.get("version", 2) != 2:
        raise ValueError("WE1 只接收单条当前方案，不接收宏、等待、旧版或附加操作")
    if (
        row.get("basis") != "raw"
        or row.get("currentBasis", "absolute") != "absolute"
        or str(row.get("area", "")).strip()
    ):
        raise ValueError("无源 WE1 需使用原始参比和绝对电流，不能按 RHE 或面积驱动")
    row = deepcopy(row)
    tech = row["tech"]
    fields = row.get("fields")
    required = acquisition_fields(tech, fields)
    if tech == "lsv" and isinstance(fields, dict) and fields.get("openCircuit", "off") != "off":
        raise ValueError("实测开路电位居中需使用普通样品采集")
    if tech == "be" and type(fields) is dict:
        required -= {"beGuard", "beRunTime", "auto", "sens"} - fields.keys()
        if str(fields.get("beRunTime", "")).strip():
            raise ValueError("此项台架诊断不支持运行时间截止，请使用普通样品电解入口")
    if type(fields) is not dict or fields.keys() != required:
        raise ValueError("WE1 方案缺少参数或含未知实验参数")
    if any(type(x) not in (str, int, float) for x in fields.values()):
        raise ValueError("WE1 实验参数格式无效")
    if tech == "be":
        if fields.get("auto") != "on" and "sens" in fields and not _exact(fields, "sens", 0.0001):
            raise ValueError("此项 BE 台架诊断只核对过默认灵敏度。其他固定档请使用普通样品入口")
        validate([row])
        f, _ = resolve_trial(row, TECH)

        def scaled(key, scale):
            raw = str(fields.get(key, "")).strip()
            value = Decimal(raw) * scale if raw else Decimal(0)
            if not value.is_finite() or value != value.to_integral_value():
                raise ValueError("BE 截止数值精度超出已核对域")
            return int(value)
        profile = dict(
            ratio_milli_pct=scaled("ratio", be_endpoint.RATIO_SCALE),
            charge_pc=scaled("charge", be_endpoint.CHARGE_SCALE),
        )
        mv,ms=scaled("ei",1000),scaled("dt",1000)
        count = be_endpoint.MAX_POINTS
        if str(fields.get("beGuard","")).strip():
            count,remainder=divmod(scaled("beGuard",1000),ms)
            if remainder:
                raise ValueError("BE 保护时长必须为完整采样间隔的整数倍")
        if not _exact(fields,"preTime",0):
            profile.update(pre_mv=scaled("pre",1000),pre_ms=scaled("preTime",1000))
        if "pre_ms" in profile or (abs(mv),ms,count) != (5,100,be_endpoint.MAX_POINTS):
            profile.update(mv=mv,ms=ms,count=count)
        if fields.get("auto") == "on":
            profile["auto"] = 1
        be_endpoint.thresholds(profile)
        config = we1_check.selection("BE", reverse=mv < 0, profile=profile)
    elif tech in ("cp", "cpcr", "istep"):
        count = validate([row])[0]["samples"]
        config = we1_current.resolve(tech, fields)
        f = resolve_trial(row, TECH)[0] if tech == "cp" else fields.copy()
    else:
        audit = compile_sample_plan(row)
        f = audit["rawFields"]
        count = audit["nominal"]["sampleCount"]
        code = next((c for c, value in we1_range.CODES.items() if _exact(fields, "sens", value)), None)
        if (code is None and not _exact(fields, "sens", "0.0001")) or not _exact(fields, "qt", 0) or f["aux"] != "off":
            raise ValueError("WE1 要求固定 0.1、1 或 10 mA/V、静置 0 s、关闭辅助输入")
        extra = {} if code is None else dict(range_code=code)
        if tech == "it":
            ms = round(f["dt"] * 1000)
            mv = round(f["ei"] * 1000)
            charge = Decimal(str(fields["charge"])) if str(fields.get("charge", "")).strip() else Decimal(0)
            charge_pc = charge * it_endpoint.CHARGE_SCALE
            if (
                not _exact(fields, "ei", Decimal(mv) / 1000)
                or not _exact(fields, "duration", Decimal(ms * count) / 1000)
                or not _exact(fields, "dt", Decimal(ms) / 1000)
                or f["scales"] != "1"
                or not charge_pc.is_finite() or charge_pc != charge_pc.to_integral_value()
            ):
                raise ValueError("i-t WE1 要求整数毫伏电位、完整整数采样周期、单标度与明确电量")
            profile = dict(ms=ms, count=count, mv=mv, charge_pc=int(charge_pc), **extra)
            it_endpoint.bounds(profile)
            # Preserve the exact configuration identity of older VLTs.
            # Only the new legal parameter/cutoff profiles use the new schema.
            if not extra and mv in (-5, 5) and not charge_pc and (ms, count) in we1_check.IT_CLOCKS:
                profile = dict(ms=ms, count=count)
            config = we1_check.selection("i-t", reverse=mv < 0, profile=profile)
        else:
            cv = tech == "cv"
            up = f["pn"] == "p" if cv else f["ei"] < f["ef"]
            rate = int(f["v"])
            step = int(f["si"])
            if f["auto"] == "on":
                extra = dict(range_code=3, auto=1)
            def mv_value(key):
                value = Decimal(str(fields[key])) * 1000
                if not value.is_finite() or value != value.to_integral_value():
                    raise ValueError("WE1 原始电位须为整数毫伏")
                return int(value)
            start_mv = mv_value("ei")
            if cv:
                lo, hi, legs = mv_value("el"), mv_value("eh"), int(f["cl"])
                if not _exact(fields, "cl", legs) or str(fields["endE"]).strip():
                    raise ValueError("WE1 CV 不指定末段终点，只支持完整扫描段")
            else:
                end = mv_value("ef")
                lo, hi, legs = min(start_mv, end), max(start_mv, end), 1
            if (
                not _exact(fields, "v", rate)
                or not _exact(fields, "si", step)
                or (not extra and step != 1)
                or (not 1 <= rate <= 200 if extra else rate not in we1_check.SCAN_RATES[TECH[tech]])
                or f["auto"] not in ("off", "on")
            ):
                raise ValueError("WE1 需整数毫伏采样、已核对扫速。原低幅档仅限 1 mV")
            legacy = not extra and (
                lo == -10 and hi == 10
                and (start_mv == 0 and legs == 2 if cv else start_mv == (-10 if up else 10))
            )
            if legacy:
                # Old exact profile identity is used when reopening older VLTs.
                if not audit["benchPrimaryAudit"]:
                    raise ValueError("旧 WE1 扫描与原厂核对参数不符")
                profile = dict(rate=rate)
            else:
                profile = dict(start_mv=start_mv, low_mv=lo, high_mv=hi, legs=legs, rate=rate, **extra)
                if step != 1:
                    profile["step_mv"] = step
                we1_scan.build(TECH[tech], profile, up=up)
            config = we1_check.selection(TECH[tech], reverse=not up, profile=profile)
    plan = we1_check.program(**we1_check.configuration(config))
    spec = plan.channel(dict(channel=1, span=getattr(plan, "span", 10), gain=1.0, zero=0.0))
    if tech == "cp" and (plan.current_count or not plan.timed) and count is None:
        count = plan.voltage_count + plan.current_count
    if count != spec.length:
        raise ValueError("方案点数与 WE1 驱动不符")
    it_variable = tech == "it" and it_endpoint.has_charge(config.get("profile"))
    return config, dict(
        inputPlan=row,
        method=plan.method,
        rawFields=f,
        **(dict(loadLimits=we1_range.limits(plan)) if we1_range.active(plan) else {}),
        **(dict(automaticRange=True, initialRangeCode=plan.range_code) if spec.mode == 14 else {}),
        **(dict(automaticRange=True, initialRangeCode=3) if tech == "be" and plan.automatic else {}),
        **(dict(preElectrolysis=dict(points=be_endpoint.pre_points(profile),intervalMs=100,mv=profile["pre_mv"]))
           if tech=="be" and "pre_ms" in profile else {}),
        samples=count,
        intervalS=round(spec.interval, 6),
        durationS=None if tech == "be" or we1_cp.variable(plan) else round(spec.interval, 6) * count,
        **(dict(nativeCP=we1_cp.summary(plan)) if tech == "cp" and config.get("profile") else {}),
        **(
            dict(
                nativeScan=dict(
                    firstLegPoints=plan.first // plan.step_mv,
                    fullLegPoints=(plan.high_mv - plan.low_mv) // plan.step_mv,
                    legs=plan.segments,
                    scope="vendor-replay-and-synthetic-usb",
                    hardwareVerified=False,
                )
            )
            if isinstance(plan, we1_scan.Scan)
            else {}
        ),
        **(
            dict(endpointGuardPoints=count, endpointGuardSeconds=it_endpoint.receive_budget(spec.interval,count), ending="host-be-threshold")
            if tech == "be"
            else dict(
                ending="host-it-charge-or-time",
                maximumSamples=count,
                maximumDurationS=round(spec.interval, 6) * count,
                chargeLimitC=config["profile"]["charge_pc"] / it_endpoint.CHARGE_SCALE,
            )
            if it_variable
            else {}
        ),
        load="WE1",
        target="local",
        sampleAllowed=False,
    )
