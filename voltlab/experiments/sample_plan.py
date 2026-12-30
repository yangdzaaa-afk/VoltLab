"""Offline CV / LSV / i-t plan preparation, never a device command generator.

The user-facing planning model freezes physical values. The native 21.02
host inputs and candidate request layouts below come from the existing
isolated replay harness, not from a verified real-sample acquisition.
"""

from copy import deepcopy
from hashlib import sha256

from voltlab.acquisition.decoders.adc import single
from voltlab.acquisition.requests import SITES, WORDS, check_method_slot, inspect_request
from voltlab.experiments.methods import METHODS
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.experiments.station import resolve_trial, validate
from voltlab.formats.chi_archive import NUMBER

SUPPORTED = {"cv": "CV", "lsv": "LSV", "it": "i-t"}
PLAN_FIELDS = {
    "tech",
    "name",
    "version",
    "basis",
    "ref",
    "area",
    "currentBasis",
    "fields",
    "macro",
    "legacyFields",
    "waitBefore",
    "detail",
}
# Discrete cases actually enumerated by tools.verify.acquisition.dummy.verify.
_REPLAY_IT_INTERVALS = (0.02, 0.05, 0.1, 0.125, 0.2, 0.25, 0.5)
_REPLAY_IT_COUNTS = (2, 3, 10, 35, 60, 100, 300, 600)


def _host_inputs(method, f):
    """Inputs written at the original host's isolated replay boundary.

    Float fields in tools/verify/acquisition/{dummy,ocpt_run,scan_axis}.py
    are single precision. These are audit values, not a device packet.
    """
    values = {"0x15CC": f["ei"], "0x1608": f["sens"]}
    if method in ("LSV", "CV"):
        cv = method == "CV"
        up = f["pn"] == "p" if cv else f["ef"] > f["ei"]
        segments = int(f["cl"]) if cv else 1
        values.update(
            {
                "0x15D8": f["eh" if up else "el"] if cv else f["ef"],
                "0x15DC": f["eh"] if cv else max(f["ei"], f["ef"]),
                "0x15E0": f["el"] if cv else min(f["ei"], f["ef"]),
                "0x15E8": f["v"] / 1000,
                "0x15F0": int(up),
                "0x15F4": segments,
                "0x15F8": segments,
                "0x15FC": f["si"] / 1000,
                "0x1604": f["si"] / 1000,
            }
        )
    else:
        values.update({"0x1604": f["dt"], "0x1620": f["duration"]})
    ints = {"0x12F0": NUMBER[method]}
    # Only the 12 decade sensitivities were independently checked via
    # the native range_pair() function. Never round another value to a
    # supported hardware range; this is a candidate, not range selection.
    for i in range(12):
        if f["sens"] == 10.0 ** (-i - 1):
            ints["0x12FC"] = i
            break
    return {"float32": {off: single(v) for off, v in values.items()}, "integer": ints}


def _millivolts(value):
    m = value * 1000
    # Tolerate tiny binary64 representation error only, never round a
    # user setpoint to the bench grid (editor resolution is 1e-9 V).
    return round(m) if abs(m - round(m)) <= 1e-10 else None


def _bench_equivalent(row, f, samples):
    """A private reference to a previously replayed *bench* profile.

    This is deliberately not an external selection. Only the exact
    settings covered by the existing replay are considered; this helper
    does not construct or return any external sample command sequence.
    """
    from voltlab.acquisition import dummy

    if row.get("macro") or row.get("legacyFields") is not None:
        return None
    if f["sens"] != 1e-4 or f["qt"] != 0 or f["aux"] != "off":
        return None
    mv = _millivolts(f["ei"])
    if row["tech"] == "cv":
        width = _millivolts(f["eh"])
        if (
            mv != 0
            or width not in dummy.SPANS
            or _millivolts(f["el"]) != -width
            or f["cl"] != 2
            or "endE" in f
            or f["si"] != 1
            or f["auto"] != "off"
            or f["v"] not in dummy.RATES
        ):
            return None
        plan = dummy.sweep_check("CV", width, int(f["v"]), f["pn"] == "p")
    elif row["tech"] == "lsv":
        end = _millivolts(f["ef"])
        if (
            mv is None
            or end != -mv
            or abs(mv) not in dummy.SPANS
            or f["si"] != 1
            or f["auto"] != "off"
            or f["v"] not in dummy.RATES
        ):
            return None
        plan = dummy.sweep_check("LSV", abs(mv), int(f["v"]), end > mv)
    else:
        if (
            mv not in dummy.LEVELS
            or f.get("charge") is not None
            or f["scales"] != "1"
            or f["dt"] not in _REPLAY_IT_INTERVALS
            or samples not in _REPLAY_IT_COUNTS
            or f["duration"] > 30
            or abs(samples * f["dt"] - f["duration"]) > 1e-12
        ):
            return None
        try:
            plan = dummy.amperometry(mv, f["dt"], samples)
        except ValueError:
            return None
    return plan if plan.count == samples else None


def _bench_audit(plan):
    # Reuse the delimited original-method request parser. The returned
    # artifact contains only the shape and digest; never a sendable packet.
    frame = inspect_request(b"\x55\xaa" + plan.request, b"\x55\xaa")
    check_method_slot(plan.method, frame)
    return dict(
        scope="bounded-bench-native-replay-only",
        slot=frame.slot,
        wordCount=len(frame.words),
        primaryBodySha256=sha256(plan.request).hexdigest(),
        samples=plan.count,
        intervalS=plan.interval,
        acquisitionMode=plan.timing.mode,
        rangeCode=plan.range_code,
        # The earlier replay matrix did not exercise every internal count in
        # the external negative control. It used ten i-t points per interval.
        priorExternalNegativeControlCovered=plan.method in ("CV", "LSV") or plan.count == 10,
        externalSequenceAvailable=False,
        hardwareReady=False,
    )


def compile_sample_plan(row):
    """Freeze one valid sample plan into an auditable, non-dispatchable record.

    Raw values and nominal sampling are useful at any valid setting. Known
    host input offsets and candidate request layouts are evidence hints,
    not full routing. An exact bounded bench may have a request digest;
    no plan produced here authorizes real sample output.
    """
    if not isinstance(row, dict) or row.get("tech") not in SUPPORTED:
        raise ValueError("离线真实样品计划预编译目前只核对 CV、LSV 和 i-t")
    row = deepcopy(row)
    extra_plan = row.keys() - PLAN_FIELDS
    if extra_plan:
        raise ValueError("真实样品计划包含尚未支持的顶层属性：" + "、".join(sorted(map(str, extra_plan))))
    fields = row.get("fields")
    if not isinstance(fields, dict):
        raise ValueError("请填写实验参数")
    extra = fields.keys() - set(METHODS[row["tech"]][1])
    if extra:
        raise ValueError("真实样品计划包含尚未支持的字段：" + "、".join(sorted(map(str, extra))))
    if any(isinstance(value, bool) for value in fields.values()):
        raise ValueError("实验参数不能用布尔值代替数字或选项")
    normalized = deepcopy(row)
    if row["tech"] == "it" and fields.get("charge") is None:
        normalized["fields"]["charge"] = ""
    info = validate([normalized])[0]
    coordinates = compile_operating_plan(normalized)
    f, samples = resolve_trial(normalized, SUPPORTED)
    method = SUPPORTED[row["tech"]]
    nominal = dict(
        sampleCount=samples,
        durationS=info["duration"],
        quietS=f["qt"],
        provenance="offline-nominal-plan",
        actualHardwareCountVerified=False,
    )
    if method in ("CV", "LSV"):
        if method == "CV":
            up = f["pn"] == "p"
            n = int(f["cl"])
            last = f.get("endE", f["eh" if up == bool(n % 2) else "el"])
            nominal.update(segments=n, lowV=f["el"], highV=f["eh"])
        else:
            last = f["ef"]
            up = last > f["ei"]
        nominal.update(
            startV=f["ei"],
            endV=last,
            scanRateVPerS=f["v"] / 1000,
            stepV=f["si"] / 1000,
            intervalS=f["si"] / f["v"],
            direction="increasing" if up else "decreasing",
            acquisitionDurationS=info["duration"] - f["qt"],
        )
    else:
        nominal.update(
            setpointV=f["ei"],
            intervalS=f["dt"],
            acquisitionDurationS=f["duration"],
            cutoff=dict(
                timeS=f["duration"],
                chargeC=f.get("charge"),
                firstConditionTarget=f.get("charge") is not None,
                verifiedHardwareStop=False,
            ),
        )
    host = _host_inputs(method, f)
    plan = _bench_equivalent(row, f, samples)
    unresolved = [
        "真实样品接通、完整发送分支及退出/端子安全尚未验收",
        "实际采样密度、时间与量程须独立现场验证",
    ]
    if f["qt"]:
        unresolved.append("非零静置的完整硬件准备路径尚未核验")
    if "endE" in f:
        unresolved.append("指定末段终点仅计入名义时序，原厂末段覆盖尚未核验")
    if f.get("auto") == "on":
        unresolved.append("自动量程的实际切换和接收分支尚未核验")
    if f["aux"] == "on":
        unresolved.append("辅助信号的完整实时采集分支尚未核验")
    if f.get("charge") is not None:
        unresolved.append("库仑量截止是名义目标，未证实真实设备终止")
    if "0x12FC" not in host["integer"]:
        unresolved.append("该灵敏度不是已核对的十二个十进固定档位之一")
    if row.get("macro") or row.get("legacyFields") is not None:
        unresolved.append("含宏或旧版参数，须复核其完整语义，未编译为设备动作")
    if info.get("nativeLongItAudit"):
        unresolved.append("24 小时原厂证据仅到主请求边界，未验证实收、完整存储或停止")
        if info["nativeLongItAudit"]["exceedsObservedCapacityField"]:
            unresolved.append("名义点数超过原厂观察到的 60000 容量字段，不能推定完整输出")
    elif plan is None:
        unresolved.append("未与既有受限台架完整回放条件精确匹配，不能生成主请求证据")
    return dict(
        inputPlan=row,
        coordinateAudit=coordinates,
        method=method,
        rawFields=f,
        referenceOffsetV=info["shift"],
        referenceScale="raw",
        nominal=nominal,
        hostInputEvidence=host,
        candidateRequestLayouts=[dict(slot=slot, wordCount=WORDS[slot]) for slot in SITES[method]],
        benchPrimaryAudit=_bench_audit(plan) if plan is not None else None,
        **({"nativeLongItAudit": info["nativeLongItAudit"]} if info.get("nativeLongItAudit") else {}),
        warnings=info["warnings"],
        unresolved=unresolved,
        externalRequestSequence=None,
        dispatchable=False,
        hardwareReady=False,
    )
