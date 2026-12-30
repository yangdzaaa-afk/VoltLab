"""Timed CP user settings through editor, actual driver, byte transport, and VLT restart."""

from copy import deepcopy
from decimal import Decimal

import pytest

from tests.desktop import test_we1_live, test_we1_plan
from voltlab.acquisition import we1_check
from voltlab.acquisition.we1_record import verify, verify_stopped
from voltlab.experiments import we1_plan
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.workflow import sessions

api = test_we1_live.api
call = test_we1_live.call
SCOPE = "external-we1-only"
CASES = [
    (5, 20, 100, 300, 1, 20, "c"), (20, 5, 300, 100, 2, 20, "a"),
    (7, 13, 200, 400, 3, 20, "c"), (19, 11, 500, 500, 4, 20, "a"),
    (5, 5, 500, 500, 2, 50, "a"), (20, 20, 250, 750, 2, 50, "c"),
    (12, 8, 250, 500, 3, 50, "a"), (6, 17, 400, 200, 4, 20, "c"),
]


def design(case, rhe=False):
    a, b, ct, at, n, dt, first = case
    row = test_we1_plan.design("cp", current=str(-Decimal(a)/1000), anodic=str(Decimal(b)/1000),
                               cathTime=str(Decimal(ct)/1000), anTime=str(Decimal(at)/1000),
                               segments=str(n), dt=str(Decimal(dt)/1000), initial=first)
    if rhe:
        row.update(basis="rhe", ref={"kind":"total", "offset":".3"})
        row["fields"].update(el=".25", eh=".35")
    return row


def review(api, row):
    offer = call(api, "instrumentPlanReview", {"row":row,"scope":SCOPE})
    assert offer["nativeCP"]["hardwareVerified"] is False
    assert offer["scope"] == SCOPE
    return offer


def start(api, offer):
    return call(api,"instrumentPlanStart",dict(token=offer["token"],scope=SCOPE,port="COM3",confirmed=True,paper={}))


@pytest.mark.parametrize("case", CASES)
def test_complete_native_cp_end_to_end(api, monkeypatch, tmp_path, case):
    a,b,ct,at,n,dt,first = case
    row = design(case, rhe=first == "a")
    wire, _, plan = test_we1_plan.substitute(monkeypatch, compile_operating_plan(row)["operationalPlan"])
    offer = review(api, row)
    tags, phases = [], []
    for i in range(n):
        tag = int(first == "a") ^ (i % 2)
        count = (ct,at)[tag] // dt
        tags.extend([tag] * count)
        phases.extend([i+1] * count)
    assert offer["program"]["points"] == len(tags)
    assert offer["nativeCP"]["cathodicPoints"] == ct // dt
    assert offer["nativeCP"]["anodicPoints"] == at // dt
    result = start(api, offer)
    api._session.thread.join(5)
    done = call(api,"poll")
    assert done["state"] == "complete", done
    [(name,(_,x,y,_))],settings,state = sessions.load(tmp_path/result["record"])
    assert state == "complete" and settings["plannedDeviceCheck"]["row"] == row
    assert name.source["设定电流 / mA"].tolist() == [(-a,b)[t]/1000 for t in tags]
    assert name.source["恒流段号"].tolist() == phases
    assert name.source["状态字节"].tolist() == tags
    assert "不是独立电流实测" in name.metadata["电流列说明"]
    record = verify(name.metadata["WE1 原始记录"])
    assert len(x) == len(y) == len(record.samples) == len(tags)
    assert record.plan == plan and record.trace["series"]["terminal_hex"] == "63"
    assert not wire.steps and wire.stops == 0
    assert call(api,"restore",result["record"])[2] == "complete"
    corrupt = deepcopy(record.trace)
    corrupt["configuration"]["profile"]["cath_ua"] += 1
    with pytest.raises((ValueError,OSError)):
        verify(corrupt)


def test_native_cp_early_stop_keeps_prefix(api, monkeypatch, tmp_path):
    row = design((6, 17, 200, 400, 3, 20, "c"))
    wire, _, _ = test_we1_plan.substitute(monkeypatch,row,"cp-split")
    result = start(api,review(api,row))
    assert wire.gate.wait(4)
    done = call(api,"end",dict(record=result["record"]))
    assert done["state"] == "stopped",done
    [(name,(_,x,_,_))],_,state = sessions.load(tmp_path/result["record"])
    trace=name.metadata["WE1 原始记录"]
    assert state == "stopped" and len(x)==len(verify_stopped(trace).samples)==6
    assert name.source["设定电流 / mA"].tolist()==[-.006]*6
    assert name.source["恒流段号"].tolist()==[1]*6
    with pytest.raises(ValueError):
        verify(trace)


def test_invalid_parameters_never_open_device(api):
    for bad in [dict(current="-.1"), dict(anodic=".051"), dict(current="-.0100001"),
                dict(anodic="-.01"), dict(cathTime=".21"), dict(cathTime=".02"),
                dict(dt=".15"), dict(segments="500"), dict(cathTime="90", anTime="90"),
                dict(el="-.004"), dict(highT=".101"), dict(switch="potential"), dict(controlRange="unknown")]:
        row = test_we1_plan.design("cp",**bad)
        assert not api.call("instrumentPlanReview",{"row":row,"scope":SCOPE})["ok"],bad
    assert api._session is None
    row=test_we1_plan.design("cp")
    config,_=we1_plan.resolve(row)
    assert "profile" not in config and we1_check.program(**we1_check.configuration(config))==we1_check.program("CP")
