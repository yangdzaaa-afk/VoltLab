"""Route editor settings to previously checked acquisition profiles.

Sample review and device checks have independent entry points. No profile
may silently substitute for another or widen an instrument driver.
"""

from copy import deepcopy
from decimal import Decimal
from uuid import uuid4

from voltlab.acquisition import dummy, noise_input, ocpt_run, passive_program, we1_check
from voltlab.desktop.controllers import capture
from voltlab.desktop.controllers import planned_capture_targets as targets
from voltlab.experiments import remaining_capture, sample_route, we1_plan
from voltlab.experiments.bench_impedance import fixed_common, integer, number
from voltlab.experiments.bench_program import PULSE_SCAN, PULSE_TIMED, configuration
from voltlab.experiments.methods import METHODS, acquisition_fields
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.experiments.station import (
    resolve_phases,
    validate,
)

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
            "impt",
        )
    )
    | PULSE_SCAN
    | PULSE_TIMED
    | WE1
)
DETACHED = frozenset(("ocp", "ecn"))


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


def we1_extra(method, row, raw, summary):
    if method == "hmv":
        program = remaining_capture.hmv(row, raw)
        if program["points"] != summary["samples"]:
            raise ValueError("HMV 方案点数与采集程序不一致")
        return program
    actual = compile_operating_plan(row)["operationalPlan"]
    config, offer = we1_plan.resolve(actual)
    if offer["samples"] != summary["samples"]:
        raise ValueError("恒流计划时序与原始方案不一致")
    return dict(we1=config, interval=offer["intervalS"], points=offer["samples"])


def resolve(row, *, external_step=False):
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
    if row["tech"] not in ("cpcr", "istep") and (
        str(row.get("area", "")).strip() or row.get("currentBasis", "absolute") != "absolute"
    ):
        raise ValueError("台架不是样品，请勿设置电极面积或电流密度")
    method = row["tech"]
    fields = row.get("fields")
    required = acquisition_fields(method, fields) if method in ("lsv", "ssf") else set(METHODS[method][1])
    if not isinstance(fields, dict) or set(fields) != required:
        raise ValueError("方案参数不完整或含额外参数，请重新核对")
    if method == "lsv" and fields.get("openCircuit", "off") != "off":
        raise ValueError("实测开路电位居中需使用普通样品采集")
    summary = validate([row])[0]
    raw = compile_operating_plan(row)["operationalPlan"]["fields"]
    fixed_common(raw)
    if method in ("be", "impt"):
        raise ValueError("可变截止仅通过独立外接 WE1 审核入口，禁止改走固定诊断")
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
        payload = dict(internal=configuration(method, raw))
    checked = dummy.resolve(
        payload["internal"], payload.get("interval"), payload.get("points"), external_step=external_step
    )
    # IMP's nominal frequency grid is actually quantized by the existing
    # frequency synthesizer. The reviewed grid is shown separately, including
    # its actual point count; unlike an unrepresented control setting this is
    # a documented implementation detail of the selected exact band.
    if method != "eis" and checked.count != summary["samples"]:
        raise ValueError("方案点数与已核对的采集程序不一致，未启动")
    return dict(payload, interval=checked.interval, points=checked.count), raw


def details(row, checked):
    result = _details(row, checked)
    if row["tech"] in ("impe", "impt") and "externalImpedance" in checked:
        from voltlab.acquisition.checks import fft_clock

        result.update(fft_clock.details(checked["externalImpedance"]["frequency"]))
    if "loadLimits" in checked:
        result["loadLimits"] = checked["loadLimits"]
    return result


def _details(row, checked):
    if row["tech"] == "cp" and "nativeCP" in checked:
        return dict(nativeCP=checked["nativeCP"])
    if row["tech"] in ("cv", "lsv") and "nativeScan" in checked:
        return dict(nativeScan=checked["nativeScan"])
    if row["tech"] == "be":
        return dict(ending=checked["ending"], endpointGuardPoints=checked["endpointGuardPoints"],
                    endpointGuardSeconds=checked["endpointGuardSeconds"],
                    **{k: checked[k] for k in ("automaticRange", "initialRangeCode","preElectrolysis") if k in checked})
    if row["tech"] == "it" and checked.get("ending") == "host-it-charge-or-time":
        review = {k: checked[k] for k in ("ending", "maximumSamples", "maximumDurationS", "chargeLimitC")}
        # Even sustained operation at the largest transient limit cannot
        # deliver a higher physical charge within this time. Do not alter
        # the user's cutoff or turn an OR endpoint into a mandatory one.
        limits = checked.get("loadLimits")
        peak = max(limits["initialA"], limits["steadyA"]) if limits else we1_check.LIMIT_A
        maximum = peak * review["maximumDurationS"]
        if review["chargeLimitC"] > maximum:
            review["guardChargeEstimateC"] = maximum
        return review
    if row["tech"] == "impt":
        return {k: checked[k] for k in ("ending", "endpointGuardPoints", "endpointGuardSeconds",
                                      "durationSeconds", "spacingSeconds", "nominalPoints")}
    if row["tech"] == "psa":
        return remaining_capture.psa_details(row)
    if row["tech"] == "eis":
        if "externalImpedance" in checked:
            from voltlab.acquisition import external_impedance

            p = external_impedance.resolve(checked["externalImpedance"], checked["interval"], checked["points"])
        else:
            p = dummy.resolve(checked["internal"], checked["interval"], checked["points"])
        return dict(
            nominalPoints=validate([row])[0]["samples"],
            frequencyHz=list(p.positions()),
            synthesizedHz=[t.synthesized for t in p.tones],
        )
    if row["tech"] == "ssf":
        p = dummy.resolve(checked.get("externalProgram", checked.get("internal")), checked["interval"], checked["points"])
        return dict(
            segmentCount=len({z.segment for z in p.positions}),
            durationSeconds=p.duration,
            intervalsMs=sorted({z.interval_ms for z in p.positions}),
        )
    return {}


def _fixture_targets(_api, _cmd, p):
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
    if method in passive_program.METHODS:
        return [existing, targets.EXTERNAL]
    if not targets.available(method):
        if method in ("be", "impt"):
            raise ValueError("可变截止采集入口暂不可用")
        return [existing]
    # The updated fixed CP path uses the physical signed input; use its
    # independently checked WE1 driver when present, not a duplicate legacy
    # resolver. CV/LSV/i-t can use either fixture, chosen explicitly.
    return [targets.EXTERNAL] if method in ("cp", "be", "impt") else [existing, targets.EXTERNAL]


def sample_status(api, _cmd, p):
    """Read the configured profile only. Never enumerate ports or request a run token."""
    if not isinstance(p, dict) or set(p) != {"method"} or not isinstance(p["method"], str):
        raise ValueError("请核对样品采集方法")
    supported = p["method"] in sample_route.METHODS_SUPPORTED
    binding = getattr(getattr(api, "_capture", None), "sample_binding", None)
    configured = supported and sample_route.available(binding)
    if configured and binding.origin == "sample-usb":
        configured = (binding.profile.noise_wiring != "none") == (p["method"] == "ecn")
    return dict(supported=supported, configured=configured)


def _noise_wiring(api):
    # Offline status compiles from the design alone, without a desktop session.
    binding = getattr(getattr(api, "_capture", None), "sample_binding", None)
    return getattr(getattr(binding, "profile", None), "noise_wiring", "none") != "none"


def acquisition_targets(api, cmd, p):
    # Compatibility for callers that list diagnostic choices alongside a sample.
    choices = _fixture_targets(api, cmd, p)
    if _noise_wiring(api):
        choices = []
    if sample_status(api, cmd, p)["configured"]:
        return [*choices, sample_route.SCOPE]
    return choices


def passive(row):
    checked, raw = resolve(row, external_step=True)
    cfg = checked.pop("internal")
    plan = passive_program.resolve(cfg, checked["interval"], checked["points"])
    return dict(checked, externalProgram=cfg, currentTripA=passive_program.limit(plan)), raw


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
    selected = p.get("scope")
    if selected != sample_route.SCOPE and _noise_wiring(api):
        raise ValueError("ECN 专用接线下不能启动台架程序")
    token = uuid4().hex
    if selected == sample_route.SCOPE:
        if queue_owner is not None and any(s["scope"] != selected for s in queue_owner["steps"]):
            raise ValueError("样品不能加入台架序列")
        _, checked, coordinates = sample_route.resolve(row)
        envelope = sample_route.checked(api._capture.sample_binding, row, checked)
        checked = dict(checked, sampleEnvelope=envelope)
        raw = coordinates["operationalPlan"]["fields"]
        api._capture.plan_offer = token, row, checked, raw, selected, None
        endpoint = {}
        if row["tech"] == "eis":
            endpoint = {k: checked[k] for k in ("nominalPoints", "frequencyHz", "synthesizedHz")}
        elif row["tech"] == "impt":
            endpoint = {
                k: checked[k]
                for k in (
                    "ending",
                    "endpointGuardPoints",
                    "endpointGuardSeconds",
                    "durationSeconds",
                    "spacingSeconds",
                    "nominalPoints",
                )
            }
        elif row["tech"] == "be":
            endpoint = dict(
                ending="sample-be-threshold",
                maximumSamples=checked["guardPoints"],
                maximumDurationS=checked["guardSeconds"],
            )
        elif row["tech"] == "psa":
            endpoint = dict(
                ending="device-tagged-end",
                maximumSamples=checked["guardPoints"],
                maximumDurationS=checked["guardSeconds"],
                previewOnlySeconds=checked["previewOnlySeconds"],
            )
        elif checked.get("variable"):
            endpoint = dict(ending="cp-potential", maximumSamples=checked["points"])
        elif checked["chargeLimitC"] is not None:
            endpoint = dict(
                ending="host-it-charge-or-time",
                chargeLimitC=float(raw["charge"]),
                maximumDurationS=float(raw["duration"]),
                maximumSamples=checked["points"],
            )
        return deepcopy(
            dict(
                token=token,
                row=row,
                raw=raw,
                program=checked,
                scope=selected,
                coordinateAudit=coordinates,
                **endpoint,
            )
        )
    choices = _fixture_targets(api, None, {"method": row.get("tech")})
    selected = p.get("scope", choices[0])
    if selected not in choices:
        raise ValueError("请选择当前方法已有驱动的台架接线，不自动切换")
    if selected == targets.EXTERNAL:
        if row["tech"] in passive_program.METHODS:
            checked, raw = passive(row)
            backend_token = None
        else:
            checked, raw, backend_token = targets.review(api, row)
        # Store the inner one-use token separately and never expose it to
        # the browser. The actual driver revalidates its own reviewed row.
        api._capture.plan_offer = token, row, checked, raw, selected, backend_token
        return deepcopy(dict(token=token, row=row, raw=raw, program=checked, scope=selected,
                             coordinateAudit=compile_operating_plan(row), **details(row, checked)))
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
    if expected == sample_route.SCOPE:
        from voltlab.reporting.appearance import preferences
        from voltlab.workflow.sample_live import SampleStream

        _, program, coordinates = sample_route.resolve(row)
        binding = api._capture.sample_binding
        envelope = sample_route.checked(binding, row, program)
        if (
            dict(program, sampleEnvelope=envelope) != checked
            or coordinates["operationalPlan"]["fields"] != raw
            or p["port"] != envelope.get("devicePort", p["port"])
            or p["port"] not in capture.candidates()
            or p.get("acceptVariableEndpoint", False)
            is not (
                row["tech"] in ("be", "psa")
                or program["chargeLimitC"] is not None
                or bool(program.get("variable"))
            )
            or p.get("acceptNativeFrequencyGrid", False) is not (row["tech"] == "eis")
            or p.get("acceptAlertOnly", False) is not (row["tech"] == "ocp")
            or p.get("acceptRdeDisconnected", False) is not (row["tech"] == "hmv")
        ):
            raise ValueError("重新核对独立样品端子、端口和保护条件")
        if capture.device_gate.blocked(p["port"]):
            raise IOError(capture.device_gate.BLOCKED)
        settings = dict(mode="raw", paper=preferences(p["paper"]),
                        plannedDeviceCheck=dict(row=row, raw=raw, program=checked, scope=expected,
                                                coordinateAudit=coordinates))
        if api._capture.sequence_slot is not None:
            tag, _ = api._capture.sequence_slot
            if tag["scope"] != expected or tag["port"] != p["port"] or tag["plan"]["program"] != checked:
                raise ValueError("样品序列与本次审核的接线或程序不符")
            settings["deviceSequence"] = tag
        return capture._start_record(api, SampleStream(row, binding, p["port"], envelope, settings=settings))
    if expected != targets.EXTERNAL and resolve(row) != (checked, raw):
        raise ValueError("方案与采集程序已变化，请重新核对")
    if (
        p.get("acceptNativeFrequencyGrid", False) is not (row["tech"] == "eis")
        or p.get("acceptAlertOnly", False) is not (row["tech"] == "ocp")
        or p.get("acceptRdeDisconnected", False) is not (row["tech"] == "hmv")
        or p.get("acceptVariableEndpoint", False) is not (row["tech"] in ("psa", "be", "impt") or checked.get("ending") == "host-it-charge-or-time")
    ):
        raise ValueError("请核对本方法专属确认：频率格、开路限值提醒、RDE 空置或可变终点")
    context = dict(row=row, raw=raw, program=checked, scope=expected,
                   coordinateAudit=compile_operating_plan(row), **details(row, checked))
    if expected == targets.EXTERNAL:
        if row["tech"] in passive_program.METHODS:
            if backend_token is not None or passive(row) != (checked, raw):
                raise ValueError("外接方案与已审核的采集程序不一致")
            return capture.start_passive(api, p, context)
        return targets.start(api, row, backend_token, p["port"], p["paper"], plan_context=context)
    if expected == "we1-dummy-only":
        cfg = checked["we1"]
        if cfg["method"] in ("ISTEP", "CPCR", "HMV", "PSA") and "profile" in cfg:
            return capture._start_we1(
                api, dict(target="local", port=p["port"], we1Connected=True, options={"paper": p["paper"]}),
                cfg, design=context["coordinateAudit"]["operationalPlan"], plan_context=context,
            )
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
    "instrumentSampleStatus": sample_status,
    "instrumentPlanTargets": acquisition_targets,
    "instrumentPlanReview": review,
    "instrumentPlanStart": start,
}
