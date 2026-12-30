"""Common editor routes reach the pinned real Windows WE1 driver.

The Windows branch's independent byte/echo fixture replaces only the USB
transport. Normal driver, calibrated conversion, Recorder, and VLT readback
all remain real. No serial port, hardware, or external service is opened.
"""

from copy import deepcopy

import pytest

from tests.desktop import test_we1_live, test_we1_plan
from voltlab.acquisition import dummy, we1_check
from voltlab.acquisition.we1_record import verify, verify_stopped
from voltlab.desktop.controllers import capture
from voltlab.experiments import we1_plan
from voltlab.workflow import sessions

api = test_we1_live.api
call = test_we1_live.call
TARGET = "external-we1-only"


def review(api, row):
    targets = call(api, "instrumentPlanTargets", {"method": row["tech"]})
    assert targets == ([TARGET] if row["tech"] == "cp" else ["internal-resistor-only", TARGET])
    offered = call(api, "instrumentPlanReview", {"row": row, "scope": TARGET})
    assert offered["scope"] == TARGET and offered["row"] == row
    # Never expose the inner device authorization token.
    assert offered["token"] != api._capture.we1_review[0]
    return offered


def start(api, offer):
    return call(
        api,
        "instrumentPlanStart",
        dict(token=offer["token"], scope=TARGET, port="COM3", confirmed=True, paper={}),
    )


@pytest.mark.parametrize(
    "tech,reverse,extra",
    [
        ("cv", False, {"v": "20"}),
        ("cv", True, {"v": "100"}),
        ("lsv", False, {"v": "10"}),
        ("lsv", True, {"v": "50"}),
        ("it", False, {"dt": ".02", "duration": "2"}),
        ("it", True, {"dt": ".05", "duration": "1.75"}),
        ("it", False, {"dt": ".5", "duration": "1.5"}),
        ("cp", False, {}),
        ("cp", True, {}),
    ],
)
def test_actual_shared_editor_we1_complete(api, monkeypatch, tmp_path, tech, reverse, extra):
    row = test_we1_plan.design(tech, reverse, **extra)
    wire, waits, native = test_we1_plan.substitute(monkeypatch, row)
    saved = deepcopy(row)
    offer = review(api, row)
    expected = we1_plan.resolve(saved)[1]
    assert offer["program"]["points"] == expected["samples"]
    assert offer["program"]["interval"] == expected["intervalS"] and not wire.sent
    # Neither the editor object nor the API reply can mutate the frozen plan.
    row["fields"]["dt" if tech in ("it", "cp") else "v"] = "10000"
    offer["row"]["name"] = "changed"
    reply = start(api, offer)
    api._session.thread.join(4)
    terminal = call(api, "poll")
    assert terminal["state"] == "complete" and terminal["frame"], terminal.get("error")
    assert not wire.steps and api._capture.we1_review is None
    [(name, (kind, x, y, _))], settings, status = sessions.load(tmp_path / reply["record"])
    assert status == "complete" and settings["basis"] == "original" and name.metadata["实验方案"] == saved
    trace = name.metadata["WE1 原始记录"]
    checked = verify(trace)
    assert name.metadata["端口关闭"] and y.tolist() == [v.value for v in checked.samples]
    if tech == "cp":
        assert name.source["设定电流 / mA"][0] == (0.01 if reverse else -0.01)
    else:
        assert x.tolist() == list(dummy.coordinates(native, checked.spec)) and waits == [0.001, 0.001]
    assert call(api, "restore", reply["record"])[2] == "complete"
    assert not api.call(
        "instrumentPlanStart",
        dict(token=offer["token"], port="COM3", scope=TARGET, confirmed=True, paper={}),
    )["ok"]


@pytest.mark.parametrize(
    "tech,fault,points", [("cv", "stop", 4), ("lsv", "stop", 4), ("cp", "cp-split", 6)]
)
def test_actual_shared_editor_we1_prefix(api, monkeypatch, tmp_path, tech, fault, points):
    row = test_we1_plan.design(tech)
    wire, _, native = test_we1_plan.substitute(monkeypatch, row, fault)
    reply = start(api, review(api, row))
    assert wire.gate.wait(4)
    live = test_we1_live.wait_for_frame(api)
    assert live["points"] == points
    mark = call(api, "pin", {"note": "planned prefix"})
    terminal = call(api, "end", dict(record=reply["record"]))
    assert terminal["state"] == "stopped" and terminal["points"] == points, terminal.get("error")
    items, _, state = sessions.load(tmp_path / reply["record"])
    prefix, _, marked = sessions.load(tmp_path / reply["record"], mark, cut=True)
    assert (
        state == "stopped"
        and marked == "bookmark"
        and len(items[0][1][1]) == len(prefix[0][1][1]) == points
    )
    raw = items[0][0].metadata["WE1 原始记录"]
    assert len(verify_stopped(raw).samples) == points and items[0][0].metadata["实验方案"] == row
    if tech == "cp":
        assert raw["stop"]["excess_bytes"] == 4 and raw["series"]["pending_tag_hex"] == "00"


def test_wrong_scope_and_stale_inner_tokens_never_open(api, monkeypatch):
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("must not enumerate"))
    row = test_we1_plan.design("cv")
    for invalid in [
        dict(row, basis="rhe"),
        test_we1_plan.design("cv", cl="3"),
        test_we1_plan.design("cv", endE="0"),
        test_we1_plan.design("it", charge="100001"),
    ]:
        assert not api.call("instrumentPlanReview", {"row": invalid, "scope": TARGET})["ok"]
    offer = review(api, row)
    assert not api.call(
        "instrumentPlanStart",
        dict(token=offer["token"], scope="internal-resistor-only", port="COM3", confirmed=True, paper={}),
    )["ok"]
    assert api._capture.we1_review is None and api._session is None
    # A second independent review invalidates both old authorizations.
    offer = review(api, row)
    other = call(api, "instrumentPlanReview", {"row": row, "scope": "internal-resistor-only"})
    assert other["scope"] == "internal-resistor-only" and api._capture.we1_review is None
    assert not api.call(
        "instrumentPlanStart",
        dict(token=offer["token"], scope=TARGET, port="COM3", confirmed=True, paper={}),
    )["ok"]
    assert api._session is None


def test_existing_parameter_domains_change_exact_requests_and_points():
    # Demonstrate actual variable command generation, not only method names.
    from tests.desktop.test_planned_capture import plan
    from voltlab.desktop.controllers.planned_capture import resolve

    cv = plan("cv")
    cv["fields"].update(v="10", el="-.01", eh=".01")
    a = dummy.resolve(resolve(cv)[0]["internal"])
    cv["fields"].update(v="100", el="-.02", eh=".02", pn="n")
    b = dummy.resolve(resolve(cv)[0]["internal"])
    assert a.request != b.request and (a.count, b.count) == (30, 60) and a.interval != b.interval
    it = plan("it")
    c = resolve(it)[0]
    it["fields"].update(ei="-0.01", duration="3", dt=".25")
    d = resolve(it)[0]
    x = dummy.resolve(c["internal"], c["interval"], c["points"])
    y = dummy.resolve(d["internal"], d["interval"], d["points"])
    assert x.request != y.request and x.mv != y.mv and x.interval != y.interval

    # Existing external driver changes actual launch request and sample prefix
    # with a user-selected rate; its independently checked scope is distinct.
    def program(rate):
        config, _ = we1_plan.resolve(test_we1_plan.design("cv", v=str(rate)))
        return we1_check.program(**we1_check.configuration(config))

    p, q = program(20), program(100)
    assert p.count == q.count == 30 and p.interval != q.interval and p.request != q.request


def test_frequency_change_selects_native_tones_not_ideal_substitute():
    from tests.desktop.test_planned_capture import plan
    from voltlab.desktop.controllers.planned_capture import details, resolve

    row = plan("eis")
    a = resolve(row)[0]
    a_native = dummy.resolve(a["internal"])
    a_details = details(row, a)
    row["fields"].update(high="1000", low="100", ppd="5")
    b = resolve(row)[0]
    b_native = dummy.resolve(b["internal"])
    b_details = details(row, b)
    assert a_native.tones[0].request() != b_native.tones[0].request()
    assert a_details["frequencyHz"] != b_details["frequencyHz"] and a["points"] != b["points"]
    assert b_details["frequencyHz"] == list(b_native.positions())


def test_actual_ui_selects_fixture_before_review_and_never_switches_target():
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for actual UI route")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/instrument.js"
    replay = r"""
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm')
const calls=[], dialogs=[];const editor={name:'planned',tech:'cv',basis:'raw',fields:{ei:'0'}};
const make=(tag,t='')=>({tag,textContent:t,isConnected:true,children:[],append(...v){this.children.push(...v)}})
const sandbox={playing:false,watching:false,pendingScale:false,view:'wave',files:[],defs:{ei:['Initial potential / V']},row:()=>editor,payload:()=>({}),paper:()=>({}),el:make,
select:(rows)=>({...make('select'),options:rows,value:'COM3'}),line:(t,v)=>{const n=make('line',t);n.append(v);return n},btn:(t,fn)=>({...make('button',t),run:fn}),dialog:(t,body)=>dialogs.push(body[0]),document:{createTextNode:t=>t},$:()=>({open:true}),
api:async(cmd,p)=>{calls.push([cmd,p]);if(cmd==='instrumentPlanTargets')return ['internal-resistor-only','external-we1-only'];if(cmd==='instrumentPlanReview'){assert.equal(p.scope,'external-we1-only');return {token:'frozen',row:editor,raw:{ei:0},program:{we1:{method:'CV'},points:30,interval:0.05},scope:p.scope}}
if(cmd==='instrumentInfo')return {ports:['COM3'],blockedPorts:[]};if(cmd==='instrumentPlanStart')return {record:'r.vlt'};assert.fail(cmd)},signalInput:{present:async()=>calls.push(['present'])}};
vm.createContext(sandbox);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),sandbox);
(async()=>{await vm.runInContext('plannedInstrumentDialog()',sandbox);assert.deepEqual(calls.map(x=>x[0]),['instrumentPlanTargets']);const buttons=dialogs[0].children.filter(x=>x.tag==='button');assert.equal(buttons.length,2);await buttons[1].run();assert.deepEqual(calls.map(x=>x[0]),['instrumentPlanTargets','instrumentPlanReview','instrumentInfo']);const second=dialogs[1],go=second.children.find(x=>x.tag==='button'),check=second.children.find(x=>x.tag==='label').children[0];assert.equal(go.disabled,true);check.checked=true;check.onchange();await go.run();assert.equal(calls[3][1].scope,'external-we1-only');assert.equal(calls[3][1].confirmed,true);assert.equal(calls[3][1].token,'frozen');assert.deepEqual(calls.map(x=>x[0]),['instrumentPlanTargets','instrumentPlanReview','instrumentInfo','instrumentPlanStart','present'])})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", replay, str(script)], check=True, timeout=10)
