"""Common editor through real Link and VLT, with asymmetric original coordinates."""

from copy import deepcopy

import numpy as np
import pytest

from tests.acquisition.test_we1_scan_native import CASES
from tests.desktop import test_we1_live, test_we1_plan
from voltlab.acquisition import we1_check
from voltlab.acquisition.checks import we1_scan
from voltlab.acquisition.we1_record import verify, verify_stopped
from voltlab.experiments import we1_plan
from voltlab.experiments.operating_plan import compile_operating_plan
from voltlab.workflow import sessions

api = test_we1_live.api
call = test_we1_live.call
SCOPE = "external-we1-only"


def design(case, rhe=False):
    d = test_we1_plan.design(case["method"].lower())
    off = .3 if rhe else 0
    if rhe:
        d.update(basis="rhe",ref={"kind":"total","offset":".3"})
    fields = d["fields"]
    fields.update(ei=str(case["start_mv"]/1000+off),v=str(case["rate_mv_s"]))
    if case["method"] == "CV":
        fields.update(el=str(case["low_mv"]/1000+off),eh=str(case["high_mv"]/1000+off),
                      cl=str(case["legs"]),pn="p" if case["up"] else "n")
    else:
        fields["ef"] = str((case["high_mv"] if case["up"] else case["low_mv"])/1000+off)
    return d


def review(api,d):
    offer=call(api,"instrumentPlanReview",{"row":d,"scope":SCOPE})
    assert offer["scope"]==SCOPE
    return offer


def start(api,offer):
    return call(api,"instrumentPlanStart",dict(token=offer["token"],scope=SCOPE,port="COM3",confirmed=True,paper={}))


@pytest.mark.parametrize("index,rhe",[(0,False),(1,True),(2,False),(3,False),(4,True),(5,False),(6,False),(7,False)])
def test_asymmetric_original_coordinates_and_vlt(api,monkeypatch,tmp_path,index,rhe):
    case=CASES[index]
    d=design(case,rhe)
    raw=compile_operating_plan(d)["operationalPlan"]
    wire,waits,p=test_we1_plan.substitute(monkeypatch,raw)
    offer=review(api,d)
    assert offer["program"]["points"]==case["count"]
    r=start(api,offer)
    api._session.thread.join(5)
    done=call(api,"poll")
    assert done["state"]=="complete",done
    [(name,(_,x,y,_))],settings,state=sessions.load(tmp_path/r["record"])
    assert state=="complete" and settings["plannedDeviceCheck"]["row"]==d
    assert x.tolist()==case["x"] and np.isfinite(y).all()
    assert name.source["扫描段号"].tolist()==[p.segment(i) for i in range(p.count)]
    assert name.metadata["扫描起点 / V vs. Ref."]==case["start_mv"]/1000
    trace=name.metadata["WE1 原始记录"]
    assert verify(trace).spec.length==case["count"] and trace["closed"]
    assert wire.stops==2 and not wire.steps and waits==[.001,.001]
    assert call(api,"restore",r["record"])[2]=="complete"
    from voltlab.workflow import we1_data

    legacy, _, _ = sessions.load(tmp_path / r["record"])
    old = legacy[0][0].metadata
    old["验证范围"] = "原厂完整报文/坐标内存回放及合成USB，外接实机待验"
    we1_data.check_complete(legacy)
    assert old["验证范围"].endswith("外接实机待验")
    old["扫描段数"] += 1
    with pytest.raises(ValueError, match="原码复算"):
        we1_data.check_complete(legacy)
    old["扫描段数"] -= 1
    old["验证范围"] = "其他状态"
    with pytest.raises(ValueError, match="原码复算"):
        we1_data.check_complete(legacy)
    bad=deepcopy(trace); bad["configuration"]["profile"]["low_mv"]-=1
    with pytest.raises((ValueError,OSError)):
        verify(bad)


def test_asymmetric_early_stop_prefix(api,monkeypatch,tmp_path):
    case=CASES[1]
    d=design(case)
    wire,_,p=test_we1_plan.substitute(monkeypatch,d,"stop")
    r=start(api,review(api,d))
    assert wire.gate.wait(4)
    result=call(api,"end",dict(record=r["record"]))
    assert result["state"]=="stopped",result
    [(name,(_,x,_,_))],_,state=sessions.load(tmp_path/r["record"])
    assert state=="stopped" and x.tolist()==case["x"][:4]
    assert len(verify_stopped(name.metadata["WE1 原始记录"]).samples)==4


def test_scope_and_native_failure_bounds(api):
    # All previously rejected original span cases remain closed.
    for args in [
        dict(ei="0",el="-.005",eh=".005",cl="2",v="20"),
        dict(ei="0",el="-.004",eh=".005",cl="2",v="20"),
        dict(ei="0",el="-.002",eh=".002",cl="3",v="20"),
        dict(ei="0",el="-.01",eh=".011",cl="2",v="50"),
        dict(ei="0",el="-.009",eh=".009",cl="2",v="20",si="2"),
        dict(ei="0",el="-.009",eh=".009",cl="2",v="20",endE=".001"),
        dict(ei="0",el="-.01",eh=".01",cl="4",v="20"),
    ]:
        d=test_we1_plan.design("cv",**args)
        assert not api.call("instrumentPlanReview",{"row":d,"scope":SCOPE})["ok"]
    for args in [dict(ei="-.005",ef=".005",v="10"),dict(ei="0",ef=".01",v="100"),
                 dict(ei="-.004",ef=".005",v="20")]:
        d=test_we1_plan.design("lsv",**args)
        assert not api.call("instrumentPlanReview",{"row":d,"scope":SCOPE})["ok"]
    for method in ("cv","lsv"):
        d=test_we1_plan.design(method)
        p=we1_check.program(**we1_check.configuration(we1_plan.resolve(d)[0]))
        assert type(p) is not we1_scan.Scan
    assert api._session is None


@pytest.mark.parametrize("method,rate,start,lo,hi,legs,up,axis_mV", [
    ("CV",20,1,-7,6,2,True,[1,2,3,4,5,6,5,4,3,2,1,0,-1,-2,-3,-4,-5,-6]),
    ("LSV",10,-3,-3,9,1,True,list(range(-3,9))),
])
def test_generalized_legal_parameters_not_fixed_examples(api,monkeypatch,tmp_path,method,rate,start,lo,hi,legs,up,axis_mV):
    case=dict(method=method,rate_mv_s=rate,start_mv=start,low_mv=lo,high_mv=hi,legs=legs,up=up)
    d=design(case)
    offer=review(api,d)
    wire,_,p=test_we1_plan.substitute(monkeypatch,d)
    assert offer["nativeScan"]["hardwareVerified"] is False
    assert p.count==len(axis_mV)
    r=call(api,"instrumentPlanStart",dict(token=offer["token"],scope=SCOPE,port="COM3",confirmed=True,paper={}))
    api._session.thread.join(5)
    result=call(api,"poll")
    assert result["state"]=="complete",result
    [(name,(_,x,_,_))],_,state=sessions.load(tmp_path/r["record"])
    assert state=="complete" and not wire.steps
    assert np.allclose(x,np.asarray(axis_mV)/1000,atol=2e-9,rtol=0)
    assert name.metadata["扫描段数"]==legs


@pytest.mark.parametrize('method,rate,up', [('CV',50,True),('LSV',20,False)])
def test_twenty_mv_fixture_roundtrip_and_single_only(api, monkeypatch, tmp_path, method, rate, up):
    from voltlab.acquisition import dummy
    ref = dummy.sweep_check(method,20,rate,up)
    case=dict(method=method,rate_mv_s=rate,start_mv=0 if method=='CV' else (-20 if up else 20),low_mv=-20,high_mv=20,legs=2 if method=='CV' else 1,up=up)
    d=design(case)
    wire,_,p=test_we1_plan.substitute(monkeypatch,d)
    assert not api.call('deviceQueueReview',dict(port='COM3',title='pilot',steps=[dict(row=d,scope=SCOPE)]))['ok']
    offer=review(api,d)
    assert offer['nativeScan']['hardwareVerified'] is False and offer['program']['points']==ref.count
    r=start(api,offer)
    api._session.thread.join(5)
    assert call(api,'poll')['state']=='complete'
    [(name,(_,x,y,_))],_,state=sessions.load(tmp_path/r['record'])
    assert state=='complete' and not wire.steps and wire.stops==2
    assert list(x)==list(dummy.coordinates(ref,ref.channel(dict(zero=0,gain=1))))
    assert verify(name.metadata['WE1 原始记录']).spec.length==ref.count
