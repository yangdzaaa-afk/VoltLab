"""Integrate the optional, separately verified external WE1 plan driver.

No protocol or packet construction here. The Windows team's existing
review/start handlers own the supported parameter domain, device interlocks,
single-use token, and re-resolution on start. The common editor never falls
back to the resistor path if a WE1 request fails.
"""

from copy import deepcopy

from voltlab.desktop.controllers import capture
from voltlab.experiments.operating_plan import PHYSICAL_UNITS, compile_operating_plan

EXTERNAL = "external-we1-only"
EXTERNAL_METHODS = frozenset(("it", "cv", "lsv", "cp", "be", "eis", "impe", "impt"))
METHOD_LABEL = {"it": "i-t", "cv": "CV", "lsv": "LSV", "cp": "CP", "be": "BE", "eis": "IMP", "impe": "IMPE", "impt": "IMPT"}


def available(method):
    return method in EXTERNAL_METHODS and all(
        callable(capture.COMMANDS.get(cmd))
        for cmd in ("instrumentWe1PlanReview", "instrumentWe1PlanStart")
    )


def operational(row):
    # A passive fixture has no electrode area or sample reference. Only
    # rehearse exact physical raw setpoints calculated from a design.
    if row.get("tech") not in PHYSICAL_UNITS and (
        str(row.get("area", "")).strip() or row.get("currentBasis", "absolute") != "absolute"
    ):
        raise ValueError("无源 WE1 不能使用样品面积或电流密度")
    return compile_operating_plan(row)["operationalPlan"]


def review(api, row):
    if not available(row.get("tech")):
        raise ValueError("尚未接入此方法的外接 WE1 参数采集驱动，未启动其他检查")
    raw_row = operational(row)
    response = capture.COMMANDS["instrumentWe1PlanReview"](
        api, "instrumentWe1PlanReview", {"row": raw_row}
    )
    if (
        not isinstance(response, dict)
        or response.get("scope") != EXTERNAL
        or response.get("load") != "WE1"
        or response.get("target") != "local"
        or response.get("sampleAllowed") is not False
        or response.get("inputPlan") != raw_row
        or response.get("method") != METHOD_LABEL[row["tech"]]
        or not isinstance(response.get("token"), str)
        or not response["token"]
        or type(response.get("samples")) is not int
        or response["samples"] < 2
        or type(response.get("intervalS")) not in (int, float)
        or response["intervalS"] <= 0
        or not isinstance(response.get("rawFields"), dict)
    ):
        raise ValueError("外接 WE1 驱动审核响应不完整，禁止替代运行")
    checked = dict(
        we1=dict(method=response["method"]), points=response["samples"], interval=response["intervalS"]
    )
    if "loadLimits" in response or (
        row["tech"] in ("it", "cv", "lsv") and (
            float(raw_row["fields"]["sens"]) in (0.001, 0.01) or raw_row["fields"].get("auto") == "on"
        )
    ):
        from voltlab.experiments import we1_plan

        _, local = we1_plan.resolve(raw_row)
        if "loadLimits" not in local or response.get("loadLimits") != local["loadLimits"]:
            raise ValueError("WE1 灵敏度与负载保护审核不符")
        checked["loadLimits"] = deepcopy(local["loadLimits"])
    if row["tech"] == "cp":
        from voltlab.experiments import we1_plan
        config, local = we1_plan.resolve(raw_row)
        if (response.get("nativeCP") != local.get("nativeCP")
                or response["samples"] != local["samples"] or response["intervalS"] != local["intervalS"]):
            raise ValueError("WE1 CP 恒流分段审核不符")
        if config.get("profile"):
            checked["nativeCP"] = deepcopy(local["nativeCP"])
    if row["tech"] in ("cv", "lsv") and "nativeScan" in response:
        scan = response["nativeScan"]
        if (type(scan) is not dict or scan.get("hardwareVerified") is not False
                or scan.get("scope") != "vendor-replay-and-synthetic-usb"
                or any(type(scan.get(k)) is not int for k in ("firstLegPoints", "fullLegPoints", "legs"))
                or response["samples"] != scan["firstLegPoints"] + scan["fullLegPoints"] * (scan["legs"] - 1)):
            raise ValueError("WE1 扫描分段审核不符")
        checked["nativeScan"] = deepcopy(scan)
    if row["tech"] == "be":
        from voltlab.experiments import we1_plan
        _, local = we1_plan.resolve(raw_row)
        if (response.get("ending") != "host-be-threshold"
                or any(response.get(k)!=local[k] for k in ("endpointGuardPoints", "endpointGuardSeconds","samples","intervalS"))):
            raise ValueError("BE 截止审核响应不完整")
        if any(response.get(k) != local.get(k) for k in ("automaticRange", "initialRangeCode")):
            raise ValueError("BE 自动量程审核与方案不符")
        if response.get("preElectrolysis") != local.get("preElectrolysis"):
            raise ValueError("BE 预电解审核与方案不符")
        if "preElectrolysis" in local:
            checked["preElectrolysis"] = deepcopy(local["preElectrolysis"])
        if local.get("automaticRange"):
            checked.update(automaticRange=True, initialRangeCode=local["initialRangeCode"])
        checked.update(ending=response["ending"], endpointGuardPoints=response["endpointGuardPoints"],
                       endpointGuardSeconds=response["endpointGuardSeconds"], points=None)
    it_charge = row["tech"] == "it" and bool(str(raw_row["fields"].get("charge", "")).strip())
    if it_charge != (response.get("ending") == "host-it-charge-or-time"):
        raise ValueError("i-t 电量截止审核入口不匹配")
    if it_charge:
        if (
            response.get("maximumSamples") != response["samples"]
            or response.get("maximumDurationS") != response.get("durationS")
            or type(response.get("chargeLimitC")) not in (int, float)
            or response["chargeLimitC"] <= 0
            or response["chargeLimitC"] != float(raw_row["fields"]["charge"])
        ):
            raise ValueError("i-t 库仑量截止审核响应不符")
        checked.update(points=None, **{k: response[k] for k in
                       ("ending", "maximumSamples", "maximumDurationS", "chargeLimitC")})
    if row["tech"] in ("eis", "impe", "impt"):
        from voltlab.acquisition import external_impedance

        config = response.get("impedanceProgram")
        plan = external_impedance.resolve(config, checked["interval"], checked["points"])
        if plan.method != response["method"]:
            raise ValueError("外接阻抗驱动审核方法不符")
        checked["externalImpedance"] = deepcopy(config)
        if row["tech"] == "impt":
            from voltlab.experiments import bench_impedance
            if (response.get("ending") != "native-timed-window" or
                    response.get("endpointGuardPoints") != plan.count or
                    response.get("endpointGuardSeconds") != plan.elapsed_ms / 1000 or
                    response.get("spacingSeconds") != plan.spacing_ms / 1000 or
                    response.get("durationSeconds") != plan.duration_ms / 1000):
                raise ValueError("IMPT 定时方案的审核响应不符")
            checked = bench_impedance.review_program(response)
    return checked, deepcopy(response["rawFields"]), response["token"]


def start(api, row, token, port, paper, *, plan_context=None):
    if not available(row.get("tech")):
        raise ValueError("外接 WE1 计划驱动不可用，未启动其他检查")
    raw_row = operational(row)
    return capture.COMMANDS["instrumentWe1PlanStart"](
        api,
        "instrumentWe1PlanStart",
        dict(
            row=raw_row,
            token=token,
            target="local",
            port=port,
            we1Connected=True,
            options={"paper": paper},
            **({"acceptVariableEndpoint": True} if row["tech"] in ("be", "impt") or
               plan_context is not None and plan_context.get("ending") == "host-it-charge-or-time" else {}),
            **({"acceptNativeFrequencyGrid": True} if row["tech"] == "eis" else {}),
        ),
        plan_context=plan_context,
    )
