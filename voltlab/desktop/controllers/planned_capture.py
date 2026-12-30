"""Bind reviewed editor settings to the existing instrument recording path.

This initial adapter has a deliberately finite domain: internal resistor i-t,
CV and LSV profiles already implemented by the USB driver. It is not sample
acquisition or a generic packet generator. Reject any setting not represented
by the checked driver, rather than substitute a nearby fixed program.
"""

from copy import deepcopy
from decimal import Decimal, InvalidOperation
from uuid import uuid4

from voltlab.acquisition import dummy
from voltlab.desktop.controllers import capture
from voltlab.experiments.methods import METHODS
from voltlab.experiments.station import rebase, validate


def number(value):
    try:
        result = Decimal(str(value))
    except (InvalidOperation, ValueError):
        raise ValueError("台架参数需要有效数字") from None
    if not result.is_finite():
        raise ValueError("台架参数需要有限数字")
    return result


def resolve(row):
    if not isinstance(row, dict) or row.get("tech") not in ("it", "cv", "lsv"):
        raise ValueError("当前按方案采集只支持内置电阻 i-t、CV、LSV；其他方法请勿替代执行")
    if row.get("macro") is not None or row.get("legacyFields") is not None or row.get("waitBefore"):
        raise ValueError("请先使用已复核的单项实验设计，不运行宏或人工等待序列")
    if set(row) - {"version", "name", "tech", "basis", "ref", "area", "currentBasis", "fields", "waitBefore"}:
        raise ValueError("方案包含当前入口未支持的参数")
    if str(row.get("area", "")).strip() or row.get("currentBasis", "absolute") != "absolute":
        raise ValueError("内置电阻不是样品，请勿设置电极面积或电流密度")
    method = row["tech"]
    fields = row.get("fields")
    if not isinstance(fields, dict) or set(fields) != set(METHODS[method][1]):
        raise ValueError("方案参数不完整或含额外参数，请重新核对")
    summary = validate([row])[0]
    raw = rebase(row, "raw")
    if number(raw["qt"]) != 0 or number(raw["sens"]) != Decimal("0.0001") or raw["aux"] != "off":
        raise ValueError("内置电阻仅支持静置 0 s、灵敏度 1e-4 A/V、辅助输入关闭")
    if method == "it":
        if str(raw["charge"]).strip() or raw["scales"] != "1":
            raise ValueError("内置电阻暂不支持电量截止或多显示量程")
        mv = number(raw["ei"]) * 1000
        if mv not in dummy.LEVELS:
            raise ValueError("内置电阻只支持 -10、-5、0、5、10 mV 原始电位")
        duration, interval = number(raw["duration"]), number(raw["dt"])
        points = summary["samples"]
        if duration != interval * points:
            raise ValueError("时长必须为采样间隔的整数倍；不自动更改时长")
        payload = dict(internal=dict(method="i-t", mv=int(mv)), interval=float(interval), points=points)
    else:
        if raw["auto"] != "off" or number(raw["si"]) != 1:
            raise ValueError("内置电阻扫描仅支持固定量程和 1 mV 电位间隔")
        a, rate = number(raw["ei"]), number(raw["v"])
        if rate not in dummy.RATES:
            raise ValueError("内置电阻扫描仅支持 10、20、50、100 mV/s")
        if method == "cv":
            lo, hi = number(raw["el"]), number(raw["eh"])
            up = raw["pn"] == "p"
            if a != 0 or lo != -hi or number(raw["cl"]) != 2 or str(raw["endE"]).strip():
                raise ValueError("内置 CV 仅支持从 0 V 开始、对称上下限、2 段、不指定末段终点")
            width = hi * 1000
        else:
            b = number(raw["ef"])
            up = a < b
            if a != -b:
                raise ValueError("内置 LSV 仅支持对称起止电位")
            width = abs(a) * 1000
        if width not in dummy.SPANS:
            raise ValueError("内置电阻扫描仅支持 ±10 或 ±20 mV")
        payload = dict(internal=dict(method=method.upper(), width=int(width), rate=int(rate), up=up))
    checked = dummy.resolve(payload["internal"], payload.get("interval"), payload.get("points"))
    if checked.count != summary["samples"]:
        raise ValueError("方案点数与已核对的采集程序不一致，未启动")
    return dict(payload, interval=checked.interval, points=checked.count), raw


def review(api, _cmd, p):
    api._capture.plan_offer = None
    capture._idle(api)
    api._batch.ensure_idle()
    if api._capture.pending or api._history_of is not None:
        raise ValueError("请在空闲采集窗口核对方案")
    if not isinstance(p, dict) or set(p) != {"row"}:
        raise ValueError("请选择一个实验方案")
    row = deepcopy(p["row"])
    checked, raw = resolve(row)
    token = uuid4().hex
    api._capture.plan_offer = token, row, checked, raw
    return deepcopy(dict(token=token, row=row, raw=raw, program=checked, scope="internal-resistor-only"))


def start(api, _cmd, p):
    offer, api._capture.plan_offer = api._capture.plan_offer, None
    if (
        not isinstance(p, dict) or set(p) != {"token", "port", "confirmed", "paper"}
        or not offer or p["token"] != offer[0] or p["confirmed"] is not True
        or not isinstance(p["paper"], dict)
    ):
        raise ValueError("请重新核对方案、端口和断夹条件")
    _, row, checked, raw = offer
    if resolve(row) != (checked, raw):
        raise ValueError("方案与采集程序已变化，请重新核对")
    return capture.bench(api, "instrumentStart", dict(
        checked, target="local", port=p["port"], confirmed=True, options={"paper": p["paper"]}
    ), plan_context=dict(row=row, raw=raw, program=checked, scope="internal-resistor-only"))


COMMANDS = {"instrumentPlanReview": review, "instrumentPlanStart": start}
