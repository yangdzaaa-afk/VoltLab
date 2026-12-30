"""Desktop editor -> checked USB profile -> live plot -> original VLT.

No real instrument. Only replace driver and device enumeration, retaining the
actual decoder, capture thread, file and GUI bridge. The fixture is synthetic.
"""

from copy import deepcopy
from threading import Event

import numpy as np
import pytest

from voltlab.acquisition import dummy
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.workflow import sessions


def plan(method="it"):
    fields = {k: FIELDS[k][1] for k in METHODS[method][1]}
    fields.update(qt="0")
    fields.update({
        "it": dict(ei="0.005", duration="1.2", dt="0.1"),
        "cv": dict(ei="0", el="-0.02", eh="0.02", cl="2"),
        "lsv": dict(ei="0.01", ef="-0.01", v="20"),
    }[method])
    return dict(name="checked editor", tech=method, basis="raw", fields=fields, area="", ref={})


def call(api, key, payload=None):
    result = api.call(key, payload)
    assert result["ok"], result
    return result["value"]


@pytest.mark.parametrize("method,stop,count", [("it", True, 12), ("it", False, 12), ("cv", False, 60), ("lsv", False, 20)])
def test_editor_plan_live_and_original_reopen(monkeypatch, tmp_path, method, stop, count):
    api = Api()
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    ready_event, release = Event(), Event()
    expected = plan(method)
    if method == "it":
        # RHE entered 0.305 V, with a 0.300 V explicit offset. The equipment
        # command remains +0.005 V; the resistor record does not become sample data.
        expected.update(basis="rhe", ref=dict(kind="total", offset="0.3"))
        expected["fields"]["ei"] = "0.305"
    seen = []

    def driver(port, *, confirmed, internal, interval, points, trace, received, ready, cancel):
        assert (port, confirmed, points) == ("COM8", True, count)
        spec = dummy.resolve(internal, interval, points).channel(dict(zero=0.0, gain=1.0))
        seen.append(deepcopy(internal))
        trace.update(firmware=dict(version="22.02"), connection_check=dict(passed=True, potential_V=0.0))
        ready(spec)
        for i in range(points):
            if i == 4:
                ready_event.set()
                while not release.wait(0.01) and not cancel():
                    pass
            if cancel():
                break
            received(((32768 + i) * spec.divider).to_bytes(spec.size, "little"), 0.1 + i * interval)
        trace.update(closed=True, exit_sequence="sent", series=dict(state="cancelled" if cancel() else "complete"))

    monkeypatch.setattr(dummy, "acquire", driver)
    try:
        editor = deepcopy(expected)
        reviewed = call(api, "instrumentPlanReview", {"row": editor})
        assert reviewed["program"]["points"] == count and not seen
        assert reviewed["scope"] == "internal-resistor-only"
        # The editor and returned browser object are not the frozen contract.
        editor["fields"]["qt"] = "5"
        reviewed["row"]["fields"]["qt"] = "5"
        reviewed["program"]["internal"]["method"] = "PSA"
        reply = call(api, "instrumentPlanStart", dict(token=reviewed["token"], port="COM8", confirmed=True, paper={}))
        run = api._session
        assert ready_event.wait(3), run.error
        view = call(api, "poll")
        assert view["points"] == 4 and view["frame"] and view["capture"]["origin"] == "internal"
        assert not api.call("instrumentPlanStart", dict(token=reviewed["token"], port="COM8", confirmed=True, paper={}))["ok"]
        assert not api.call("instrumentPlanReview", {"row": expected})["ok"]
        if not stop:
            release.set()
            run.thread.join(3)
        final = call(api, "end", dict(record=reply["record"]))
        n = 4 if stop else count
        assert final["state"] == ("stopped" if stop else "complete") and final["points"] == n
        assert final["library"]["ids"] == [0]
        assert seen[0]["method"] == {"it": "i-t", "cv": "CV", "lsv": "LSV"}[method]
        data, settings, state = sessions.load(run.path)
        trace, (_, x, y, _) = data[0]
        frozen = trace.metadata["核对的实验方案"]
        assert frozen["row"] == expected and frozen["program"]["internal"] == seen[0]
        assert frozen["raw"]["ei"] == ("0.005" if method == "it" else expected["fields"]["ei"])
        assert not settings.get("ref") and not settings.get("area") and not settings["shift"]
        assert trace.metadata["内置电阻"] and trace.metadata["端口关闭"]
        assert len(x) == len(y) == n and state == final["state"]
        restored, _, reopened_state = call(api, "restore", reply["record"])
        assert reopened_state == state and len(restored[0]) == 2
        np.testing.assert_array_equal(api._items[-1][1][2], y)
    finally:
        release.set()
        api._shutdown()


@pytest.mark.parametrize("change", [
    {"qt": "2"}, {"charge": "0.001"}, {"scales": "2"}, {"sens": "1e-3"}, {"aux": "on"},
    {"duration": "1.21"}, {"ei": "0.0051"}, {"unknown": "1"}, {"dt": "0.3"},
])
def test_unrepresented_parameters_fail_before_endpoint(monkeypatch, change):
    api = Api()
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("Must not enumerate hardware"))
    monkeypatch.setattr(dummy, "acquire", lambda **_: pytest.fail("Must not acquire"))
    editor = plan()
    good = call(api, "instrumentPlanReview", {"row": editor})
    editor["fields"].update(change)
    assert not api.call("instrumentPlanReview", {"row": editor})["ok"]
    assert not api.call("instrumentPlanStart", dict(token=good["token"], port="COM8", confirmed=True, paper={}))["ok"]
    assert api._session is None


def test_actual_editor_ui_uses_reviewed_plan_token(tmp_path):
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for actual UI route")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/instrument.js"
    replay = r'''
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs')
const calls=[], children=[]
const editor={name:'example',tech:'it',basis:'raw',fields:{ei:'0.005'}}
const make=(tag,t='')=>({tag,textContent:t,isConnected:true,children:[],append(...v){this.children.push(...v)},replaceChildren(...v){this.children=v}})
const sandbox={
  playing:false,watching:false,pendingScale:false,view:'wave',files:[],defs:{ei:['Initial potential / V']},
  row:()=>editor,payload:()=>({}),paper:()=>({}),el:make,
  select:(rows)=>({...make('select'),options:rows,value:'COM8'}),line:(t,v)=>{const n=make('line',t);n.append(v);return n},
  btn:(t,fn)=>({...make('button',t),run:fn}),dialog:(t,body)=>children.push(...body),
  document:{createTextNode:t=>t},$:()=>({open:true}),
  api:async(cmd,p)=>{
    calls.push([cmd,p]);
    if(cmd==='instrumentPlanReview')return {token:'frozen',row:editor,raw:{ei:'0.005'},program:{internal:{method:'i-t'},points:12,interval:0.1}};
    if(cmd==='instrumentInfo')return {ports:['COM8'],blockedPorts:[]};
    if(cmd==='instrumentPlanStart')return {record:'r.vlt'};
    assert.fail(cmd)
  },signalInput:{present:async(reply,last,device)=>{assert.equal(reply.record,'r.vlt');assert.equal(device,true);calls.push(['present'])}}
}
vm.createContext(sandbox);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),sandbox);
(async()=>{
 await vm.runInContext('plannedInstrumentDialog()',sandbox);
 assert.deepEqual(calls.map(x=>x[0]),['instrumentPlanReview','instrumentInfo']);
 const box=children[0], go=box.children.find(x=>x.tag==='button'), confirm=box.children.find(x=>x.tag==='label').children[0];
 assert.equal(go.disabled,true);confirm.checked=true;confirm.onchange();assert.equal(go.disabled,false);
 await go.run(); assert.deepEqual(calls.map(x=>x[0]),['instrumentPlanReview','instrumentInfo','instrumentPlanStart','present']);
 assert.equal(calls[2][1].token,'frozen');assert.equal(calls[2][1].confirmed,true);assert.equal('row' in calls[2][1],false);
})().catch(e=>{console.error(e);process.exitCode=1})
'''
    subprocess.run([node, "-e", replay, str(script)], check=True, timeout=10)
