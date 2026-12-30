"""Resolve a single desktop row to the bounded external passive load, never a sample."""

import json
from copy import deepcopy
from decimal import Decimal, InvalidOperation

from voltlab.acquisition import we1_check
from voltlab.acquisition.checks import be_endpoint, it_endpoint, we1_cp, we1_range, we1_scan

from .methods import METHODS
from .sample_plan import compile_sample_plan
from .station import resolve_trial, validate

TECH = {"cv": "CV", "lsv": "LSV", "it": "i-t", "cp": "CP", "be": "BE"}
KEYS = {"version", "name", "tech", "ref", "area", "fields", "basis", "currentBasis"}


def fingerprint(review):
    return json.dumps(review, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _exact(fields, key, value):
    try:
        return Decimal(str(fields[key])) == Decimal(str(value))
    except (KeyError, InvalidOperation):
        return False


def resolve(row):
    """Freeze explicit raw inputs. Never infer a passive load from the potential."""
    if type(row) is not dict or type(row.get("tech")) is not str or row["tech"] not in TECH:
        raise ValueError("WE1 参数采集支持 CV、LSV、i-t、定时 CP 与限定 BE 截止")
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
    if type(fields) is not dict or fields.keys() != set(METHODS[tech][1]):
        raise ValueError("WE1 方案缺少参数或含未知实验参数")
    if any(type(x) not in (str, int, float) for x in fields.values()):
        raise ValueError("WE1 实验参数格式无效")
    if tech == "be":
        validate([row])
        f, _ = resolve_trial(row, TECH)
        if (
            not _exact(fields, "ei", -0.005 if f["ei"] < 0 else 0.005)
            or not _exact(fields, "dt", 0.1)
            or not _exact(fields, "preTime", 0)
        ):
            raise ValueError("BE WE1 截止仅支持原始 ±5 mV、100 ms、无预电解；不替代运行")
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
        be_endpoint.thresholds(profile)
        config = we1_check.selection("BE", reverse=f["ei"] < 0, profile=profile)
        count = be_endpoint.MAX_POINTS
    elif tech == "cp":
        validate([row])
        f, count = resolve_trial(row, TECH)
        def scaled_cp(key, factor):
            value = Decimal(str(fields[key])) * factor
            if not value.is_finite() or value != value.to_integral_value():
                raise ValueError("WE1 CP 电流与时间须为整数微安和整数毫秒")
            return int(value)
        segments = int(f["segments"])
        if (
            not all(_exact(fields, k, v) for k, v in dict(el=-.05, eh=.05, lowT=0, highT=0).items())
            or not _exact(fields, "segments", segments)
            or f["switch"] != "time" or f["aux"] != "off" or f["controlRange"] != "shared"
        ):
            raise ValueError("WE1 CP 要求定时 1–4 段、±50 mV 限位、共用量程、无保持和辅助输入")
        profile = dict(cath_ua=-scaled_cp("current", 1000), an_ua=scaled_cp("anodic", 1000),
                       cath_ms=scaled_cp("cathTime", 1000), an_ms=scaled_cp("anTime", 1000),
                       sample_ms=scaled_cp("dt", 1000))
        reverse = f["initial"] == "a"
        we1_cp.build(profile, reverse=reverse, segments=segments)
        # Historical fixed CP VLT identities remain unchanged.
        if profile == dict(cath_ua=10, an_ua=10, cath_ms=500, an_ms=500, sample_ms=20):
            profile = None
        config = we1_check.selection("CP", reverse=reverse, cp_segments=segments, profile=profile)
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
                or not _exact(fields, "si", 1)
                or rate not in we1_check.SCAN_RATES[TECH[tech]]
                or f["auto"] != "off"
            ):
                raise ValueError("WE1 扫描限 1 mV 采样、已核对扫速、关闭自动量程")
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
                we1_scan.build(TECH[tech], profile, up=up)
            config = we1_check.selection(TECH[tech], reverse=not up, profile=profile)
    plan = we1_check.program(**we1_check.configuration(config))
    spec = plan.channel(dict(channel=1, span=getattr(plan, "span", 10), gain=1.0, zero=0.0))
    if count != spec.length:
        raise ValueError("方案点数与 WE1 驱动不符")
    it_variable = tech == "it" and it_endpoint.has_charge(config.get("profile"))
    return config, dict(
        inputPlan=row,
        method=plan.method,
        rawFields=f,
        **(dict(loadLimits=we1_range.limits(plan)) if we1_range.active(plan) else {}),
        samples=count,
        intervalS=round(spec.interval, 6),
        durationS=None if tech == "be" else round(spec.interval, 6) * count,
        **(dict(nativeCP=we1_cp.summary(plan)) if tech == "cp" and config.get("profile") else {}),
        **(dict(nativeScan=dict(firstLegPoints=plan.first, fullLegPoints=plan.high_mv-plan.low_mv,
                               legs=plan.segments, scope="vendor-replay-and-synthetic-usb", hardwareVerified=False))
           if isinstance(plan, we1_scan.Scan) else {}),
        **(dict(endpointGuardPoints=count, endpointGuardSeconds=4, ending="host-be-threshold") if tech == "be" else
           dict(ending="host-it-charge-or-time", maximumSamples=count,
                maximumDurationS=round(spec.interval, 6) * count, chargeLimitC=config["profile"]["charge_pc"] / it_endpoint.CHARGE_SCALE)
           if it_variable else {}),
        load="WE1",
        target="local",
        sampleAllowed=False,
    )
