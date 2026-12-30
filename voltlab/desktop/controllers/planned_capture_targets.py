"""Integrate the optional, separately verified external WE1 plan driver.

No protocol or packet construction here. The Windows team's existing
review/start handlers own the supported parameter domain, device interlocks,
single-use token, and re-resolution on start. The common editor never falls
back to the resistor path if a WE1 request fails.
"""

from copy import deepcopy

from voltlab.desktop.controllers import capture

EXTERNAL = "external-we1-only"
EXTERNAL_METHODS = frozenset(("it", "cv", "lsv", "cp"))
METHOD_LABEL = {"it": "i-t", "cv": "CV", "lsv": "LSV", "cp": "CP"}


def available(method):
    return method in EXTERNAL_METHODS and all(
        callable(capture.COMMANDS.get(cmd))
        for cmd in ("instrumentWe1PlanReview", "instrumentWe1PlanStart")
    )


def review(api, row):
    if not available(row.get("tech")):
        raise ValueError("尚未接入此方法的外接 WE1 参数采集驱动，未启动其他检查")
    response = capture.COMMANDS["instrumentWe1PlanReview"](
        api, "instrumentWe1PlanReview", {"row": deepcopy(row)}
    )
    if (
        not isinstance(response, dict)
        or response.get("scope") != EXTERNAL
        or response.get("load") != "WE1"
        or response.get("target") != "local"
        or response.get("sampleAllowed") is not False
        or response.get("inputPlan") != row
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
    return checked, deepcopy(response["rawFields"]), response["token"]


def start(api, row, token, port, paper):
    if not available(row.get("tech")):
        raise ValueError("外接 WE1 计划驱动不可用，未启动其他检查")
    return capture.COMMANDS["instrumentWe1PlanStart"](
        api,
        "instrumentWe1PlanStart",
        dict(
            row=deepcopy(row),
            token=token,
            target="local",
            port=port,
            we1Connected=True,
            options={"paper": paper},
        ),
    )
