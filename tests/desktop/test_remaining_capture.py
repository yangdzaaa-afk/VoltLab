"""Drive the actual menu, WE1 acquisition/verification and VLT with memory-only bytes."""

from copy import deepcopy
from decimal import Decimal

import numpy as np
import pytest

from tests.desktop.test_we1_plan import design as external_design
from tests.fixtures.we1 import saved_driver, simulate, synthetic, word
from voltlab.acquisition import we1_check
from voltlab.acquisition.we1_record import verify
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.workflow import sessions


def editor(*, reverse=False, preview="3", rhe=False, method="psa"):
    f = {k: FIELDS[k][1] for k in METHODS[method][1]}
    if method == "psa":
        d = Decimal("-0.010") if reverse else Decimal("0.010")
        offset = Decimal("0.300") if rhe else Decimal(0)
        f.update(
            ei=str(d + offset),
            ef=str(-d + offset),
            deposit="0.5",
            current="0.010",
            dt="0.020",
            qt="0",
            duration=preview,
        )
    return dict(
        name="synthetic endpoint check",
        tech=method,
        basis="rhe" if rhe else "raw",
        ref={"kind": "total", "offset": ".300"} if rhe else {},
        area="",
        fields=f,
    )


def call(api, name, payload):
    reply = api.call(name, payload)
    assert reply["ok"], reply
    return reply["value"]


def base(r):
    return dict(token=r["token"], paper={}, port="COM3", confirmed=True, scope=r["scope"])


@pytest.fixture
def api(monkeypatch, tmp_path):
    import serial

    def blocked(*a, **k):
        pytest.fail("attempted a physical acquisition")

    monkeypatch.setattr(serial, "Serial", blocked)
    monkeypatch.setattr(we1_check, "isolated", blocked)
    monkeypatch.setattr(capture.station, "configured", blocked)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    a = Api()
    yield a
    a._shutdown()


@pytest.mark.parametrize("reverse,preview,rhe", [(False, ".02", False), (True, "600", True)])
def test_plan_endpoint_trace_and_reopened_channels(api, reverse, preview, rhe, tmp_path, monkeypatch):
    row = editor(reverse=reverse, preview=preview, rhe=rhe)
    snap = call(api, "instrumentPlanReview", {"row": row})
    assert snap["program"]["points"] is None and snap["program"]["interval"] == 0.02
    assert snap["expectedDepositionPoints"] is snap["expectedStrippingPoints"] is None
    assert (
        snap["maximumCompletedStrippingRows"] == we1_check.MAX_STRIP - 1
        and snap["receiverAttemptBudget"] == we1_check.MAX_STRIP
    )
    assert snap["scope"] == "we1-dummy-only" and snap["previewOnlySeconds"] == float(preview)
    assert snap["program"]["we1"]["reverse"] is reverse
    assert not api.call("instrumentPlanStart", base(snap))["ok"] and api._session is None
    snap = call(api, "instrumentPlanReview", {"row": row})
    tr = synthetic(simulate(monkeypatch), "PSA", reverse)
    original = verify(tr)
    assert tr["series"]["terminal_hex"] == "63" and tr["series"]["expected_points"] is None
    monkeypatch.setattr(we1_check, "acquire", saved_driver(tr))
    payload = base(snap) | {"acceptVariableEndpoint": True}
    run = call(api, "instrumentPlanStart", payload)
    api._session.thread.join(6)
    info = call(api, "poll", {})
    assert info["state"] == "complete", info
    items, settings, state = sessions.load(tmp_path / run["record"])
    assert (
        state == "complete"
        and len(items) == 2
        and settings["plannedDeviceCheck"]["program"]["points"] is None
    )
    assert settings["plannedDeviceCheck"]["ending"] == "device-tagged-end"
    assert settings["plannedDeviceCheck"]["row"] == row
    assert [x[0].metadata["通道"] for x in items] == ["溶出电位", "沉积监测电流"]
    strip, mon = items
    assert len(mon[1][1]) == len(original.monitor) and len(strip[1][1]) == len(original.samples) == 8
    assert not np.array_equal(mon[1][1], strip[1][1])
    assert np.allclose(mon[1][1], [v.time for v in original.monitor], rtol=1e-6)
    assert strip[1][1][-1] > float(preview) if not reverse else strip[1][1][-1] < float(preview)
    assert all(i[0].metadata.get("结束方式") == "包边界终止标记" for i in items)
    assert not api.call("instrumentPlanStart", payload)["ok"]


def test_no_silent_substitutes_or_scope_bypass(api):
    for k, v in [
        ("ei", "0.0100001"),
        ("ef", "0.01"),
        ("current", "-0.01"),
        ("current", "0.001"),
        ("deposit", "0"),
        ("dt", "0.02e-1"),
        ("qt", "1"),
    ]:
        row = editor()
        row["fields"][k] = v
        assert not api.call("instrumentPlanReview", {"row": row})["ok"]
    for key in ("be", "impt"):
        error = api.call("instrumentPlanReview", {"row": editor(method=key)})
        assert not error["ok"] and ("固定" in error["error"] or "10 个完整窗" in error["error"] or "BE WE1 截止" in error["error"] or "IMPT WE1 定时" in error["error"] or "IMPT 暂限" in error["error"])
    snap = call(api, "instrumentPlanReview", {"row": editor()})
    assert not api.call(
        "instrumentPlanStart",
        base(snap) | {"scope": "internal-resistor-only", "acceptVariableEndpoint": True},
    )["ok"]
    assert api._session is None


def test_cross_target_psa_cannot_reuse_or_satisfy_old_authorizations(api, monkeypatch):
    alt = "external-we1-only"
    monkeypatch.setattr(
        capture, "candidates", lambda: pytest.fail("forbidden to probe a port on rejection")
    )
    assert call(api, "instrumentPlanTargets", {"method": "psa"}) == ["we1-dummy-only"]
    assert not api.call("instrumentPlanReview", {"row": editor(), "scope": alt})["ok"]
    previous = call(api, "instrumentPlanReview", {"row": external_design("cv"), "scope": alt})
    assert api._capture.we1_review is not None
    psa_offer = call(api, "instrumentPlanReview", {"row": editor(), "scope": "we1-dummy-only"})
    assert api._capture.we1_review is None and previous["token"] != psa_offer["token"]
    # A valid acknowledgement from a PSA dialog cannot authorize a later CP
    # program on the Windows backend, even with that backend's correct token.
    cp = call(api, "instrumentPlanReview", {"row": external_design("cp"), "scope": alt})
    assert api._capture.we1_review
    assert not api.call("instrumentPlanStart", base(cp) | {"acceptVariableEndpoint": True})["ok"]
    assert api._capture.we1_review is None and api._capture.plan_offer is None
    assert not api.call("instrumentPlanStart", base(psa_offer) | {"acceptVariableEndpoint": True})["ok"]
    assert api._session is None


def test_tagless_and_budget_edge_are_not_completed(monkeypatch):
    mem = simulate(monkeypatch)
    tr = synthetic(mem, "PSA")
    bad = deepcopy(tr)
    bad["series"].pop("terminal_hex")
    with pytest.raises(ValueError, match="结束标记"):
        verify(bad)
    # Real, unchanged receiver reads a maximum of 300 turns. A data packet in the
    # final turn leaves no budget for a terminator, even if one is present next.
    cfg = we1_check.program("PSA")
    coeff = tr["calibration"]["rows"][0] | {"hold_gain": we1_check.dac.scale(1.0)}
    spec = cfg.channel(coeff)
    raw = word(spec)
    mk, _ = mem
    link, _ = mk(raw * we1_check.MAX_STRIP + b"\x63")
    with pytest.raises((OSError, RuntimeError)):
        we1_check.execute(link, cfg, coeff)
    assert (
        link.trace["series"]["state"] == "interrupted"
        and link.trace["series"]["received"] == we1_check.MAX_STRIP
    )
    # Leave the last loop turn for the marker: exactly one fewer sample is a
    # valid reader boundary. This fast RAM burst is not a measured 299-point run.
    link, _ = mk(raw * (we1_check.MAX_STRIP - 1) + b"\x63")
    we1_check.execute(link, cfg, coeff)
    assert link.trace["series"]["terminal_hex"] == "63"
    assert link.trace["series"]["received"] == we1_check.MAX_STRIP - 1
    # A counterfeit complete report cannot claim more rows than that actual reader.
    bad = deepcopy(tr)
    ser = bad["series"]
    r = ser["readings"][-1]
    for i in range(len(ser["readings"]) + 1, we1_check.MAX_STRIP + 1):
        ser["readings"].append(r | {"index": i, "elapsed_s": r["elapsed_s"] + (i - 8) * 0.001})
    ser["received"] = len(ser["readings"])
    with pytest.raises(ValueError, match="结束标记.*预算"):
        verify(bad)
    historic = deepcopy(tr)
    historic["driver_revision"] = 6
    assert len(verify(historic).samples) == len(verify(tr).samples)


def test_variable_count_dialog_requires_its_own_confirmation():
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("real JS execution needs Node")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/instrument.js"
    js = r"""
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs')
const rec=[],nodes=[]
const mk=(tag,t='')=>{let n={tag,textContent:t,isConnected:true,children:[],append(...v){this.children.push(...v)},replaceChildren(...v){this.children=v}};nodes.push(n);return n}
const p={name:'test',tech:'psa',fields:{}};
const c={playing:false,watching:false,pendingScale:false,view:'wave',files:[],row:()=>p,el:mk,defs:{},paper:()=>({}),payload:()=>({}),
instrumentLabel:(zh,en)=>zh,$:()=>({open:true}),dialog:()=>{},document:{createTextNode:t=>t},
line:(a,b)=>{let n=mk('line',a);n.append(b);return n},select:()=>({value:'COM3',options:[{},{}]}),btn:(t,fn)=>{let n=mk('button',t);n.fn=fn;return n},
signalInput:{present:async()=>{}},api:async(name,input)=>{rec.push([name,input]);if(name==='instrumentPlanTargets')return ['we1-dummy-only'];if(name==='instrumentPlanReview')return{scope:'we1-dummy-only',row:p,raw:{duration:'12'},token:'frozen',program:{we1:{method:'PSA'},interval:.02,points:null},ending:'device-tagged-end',previewOnlySeconds:12};if(name==='instrumentInfo')return{ports:['COM3'],blockedPorts:[]};if(name==='instrumentPlanStart')return{record:'x.vlt'};throw Error(name)}}
vm.createContext(c);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),c)
;(async()=>{await c.plannedInstrumentDialog()
 const controls=nodes.filter(n=>n.tag==='input'&&n.type==='checkbox');assert.equal(controls.length,2)
 const go=nodes.find(n=>n.tag==='button'&&n.textContent==='开始采集')
 assert(go.disabled);for(const x of controls){x.checked=true;x.onchange();if(x===controls[0])assert(go.disabled)}
 assert(!go.disabled);await go.fn();const q=rec.find(e=>e[0]==='instrumentPlanStart')[1];assert(q.acceptVariableEndpoint&&q.confirmed&&q.scope==='we1-dummy-only')
 assert(nodes.some(n=>n.textContent.includes('最终点数未知'))&&!nodes.some(n=>n.textContent.includes('null 点')))})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", js, str(script)], check=True, timeout=10)
