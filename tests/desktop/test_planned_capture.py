"""Desktop editor -> checked USB profile -> live plot -> original VLT.

No real instrument. Only replace driver and device enumeration, retaining the
actual decoder, capture thread, file and GUI bridge. The fixture is synthetic.
"""

from copy import deepcopy
from threading import Event

import numpy as np
import pytest

from tests.desktop import test_instrument
from voltlab.acquisition import dummy
from voltlab.desktop.app import Api
from voltlab.desktop.controllers import capture
from voltlab.experiments.methods import FIELDS, METHODS
from voltlab.workflow import sessions


def plan(method="it"):
    fields = {k: FIELDS[k][1] for k in METHODS[method][1]}
    fields.update({"qt": "0"} if "qt" in fields else {})
    fields.update(
        {
            "it": dict(ei="0.005", duration="1.2", dt="0.1"),
            "cv": dict(ei="0", el="-0.02", eh="0.02", cl="2"),
            "lsv": dict(ei="0.01", ef="-0.01", v="20"),
            "scv": dict(ei="-0.01", ef="0.01", si="4", period="0.2", sample="0.0167", segments="1"),
            "tafel": dict(ei="-0.01", ef="0.01", slow="10", segments="1", hold="0", si="1"),
            "ca": dict(ei="0", el="-0.01", eh="0.01", count="2", pulse="0.5", fast="0.005"),
            "cc": dict(ei="0", ef="0.015", count="2", pulse="0.5", fast="0.005"),
            "step": dict(ei="0", steps="0.005:0.1,-0.005:0.15,0:0.05", cycles="3", dt="0.05"),
            "eis": dict(ei="0", low="8000", high="13000", ppd="10"),
            "impe": dict(ei="-0.01", ef="0.01", freq="2000", si="5"),
            "ocp": dict(duration="1.2", dt="0.1", el="0.001", eh="0.002"),
            "ecn": dict(duration="10", dt="0.25", signal="i"),
            "cp": dict(
                current="-0.01",
                anodic="0.01",
                cathTime="0.5",
                anTime="0.5",
                el="-0.05",
                eh="0.05",
                lowT="0",
                highT="0",
                initial="a",
                switch="time",
                segments="2",
                dt="0.02",
                controlRange="shared",
            ),
        }[method]
    )
    return dict(name="checked editor", tech=method, basis="raw", fields=fields, area="", ref={})


def call(api, key, payload=None):
    result = api.call(key, payload)
    assert result["ok"], result
    return result["value"]


@pytest.mark.parametrize(
    "method,stop,count",
    [
        ("it", True, 12),
        ("it", False, 12),
        ("cv", False, 60),
        ("lsv", False, 20),
        ("scv", False, 5),
        ("tafel", False, 20),
        ("ca", False, 200),
        ("cc", False, 200),
        ("step", False, 18),
    ],
)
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
    pause_at = 8 if method in ("ca", "cc") else 4

    def driver(port, *, confirmed, internal, interval, points, trace, received, ready, cancel):
        assert (port, confirmed, points) == ("COM8", True, count)
        spec = dummy.resolve(internal, interval, points).channel(dict(zero=0.0, gain=1.0))
        seen.append(deepcopy(internal))
        trace.update(firmware=dict(version="22.02"), connection_check=dict(passed=True, potential_V=0.0))
        ready(spec)
        for i in range(points):
            if i == pause_at:
                ready_event.set()
                while not release.wait(0.01) and not cancel():
                    pass
            if cancel():
                break
            received(((32768 + i) * spec.divider).to_bytes(spec.size, "little"), 0.1 + i * interval)
        trace.update(
            closed=True, exit_sequence="sent", series=dict(state="cancelled" if cancel() else "complete")
        )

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
        reply = call(
            api,
            "instrumentPlanStart",
            dict(token=reviewed["token"], port="COM8", confirmed=True, paper={}),
        )
        run = api._session
        assert ready_event.wait(3), run.error
        view = call(api, "poll")
        assert view["points"] == pause_at and view["frame"] and view["capture"]["origin"] == "internal"
        assert not api.call(
            "instrumentPlanStart", dict(token=reviewed["token"], port="COM8", confirmed=True, paper={})
        )["ok"]
        assert not api.call("instrumentPlanReview", {"row": expected})["ok"]
        if not stop:
            release.set()
            run.thread.join(3)
        final = call(api, "end", dict(record=reply["record"]))
        n = 4 if stop else count
        assert final["state"] == ("stopped" if stop else "complete") and final["points"] == n
        assert final["library"]["ids"] == [0]
        assert seen[0]["method"] == ("i-t" if method == "it" else method.upper())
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


@pytest.mark.parametrize(
    "change",
    [
        {"qt": "2"},
        {"charge": "0.001"},
        {"scales": "2"},
        {"sens": "1e-3"},
        {"aux": "on"},
        {"duration": "1.21"},
        {"ei": "0.0051"},
        {"unknown": "1"},
        {"dt": "0.3"},
    ],
)
def test_unrepresented_parameters_fail_before_endpoint(monkeypatch, change):
    api = Api()
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("Must not enumerate hardware"))
    monkeypatch.setattr(dummy, "acquire", lambda **_: pytest.fail("Must not acquire"))
    editor = plan()
    good = call(api, "instrumentPlanReview", {"row": editor})
    editor["fields"].update(change)
    assert not api.call("instrumentPlanReview", {"row": editor})["ok"]
    assert not api.call(
        "instrumentPlanStart", dict(token=good["token"], port="COM8", confirmed=True, paper={})
    )["ok"]
    assert api._session is None


def test_actual_editor_ui_uses_reviewed_plan_token(tmp_path):
    import shutil
    import subprocess
    from pathlib import Path

    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js required for actual UI route")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/instrument.js"
    replay = r"""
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
    if(cmd==='instrumentPlanTargets')return ['internal-resistor-only'];
    if(cmd==='instrumentPlanReview')return {token:'frozen',row:editor,raw:{ei:'0.005'},program:{internal:{method:'i-t'},points:12,interval:0.1},scope:'internal-resistor-only'};
    if(cmd==='instrumentInfo')return {ports:['COM8'],blockedPorts:[]};
    if(cmd==='instrumentPlanStart')return {record:'r.vlt'};
    assert.fail(cmd)
  },signalInput:{present:async(reply,last,device)=>{assert.equal(reply.record,'r.vlt');assert.equal(device,true);calls.push(['present'])}}
}
vm.createContext(sandbox);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),sandbox);
(async()=>{
 await vm.runInContext('plannedInstrumentDialog()',sandbox);
 assert.deepEqual(calls.map(x=>x[0]),['instrumentPlanTargets','instrumentPlanReview','instrumentInfo']);
 const box=children[0], go=box.children.find(x=>x.tag==='button'), confirm=box.children.find(x=>x.tag==='label').children[0];
 assert.equal(go.disabled,true);confirm.checked=true;confirm.onchange();assert.equal(go.disabled,false);
 await go.run(); assert.deepEqual(calls.map(x=>x[0]),['instrumentPlanTargets','instrumentPlanReview','instrumentInfo','instrumentPlanStart','present']);
 assert.equal(calls[3][1].token,'frozen');assert.equal(calls[3][1].confirmed,true);assert.equal('row' in calls[3][1],false);
})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", replay, str(script)], check=True, timeout=10)


@pytest.mark.parametrize("method,stop", [("eis", False), ("eis", True), ("impe", False)])
def test_editor_impedance_archives_actual_windows(monkeypatch, tmp_path, method, stop):
    from tests.acquisition.test_frequency import CAL, FW, RATIO, waveform
    from tests.acquisition.test_spectral import COEFF, SECOND, point

    api = Api()
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    pause, release = Event(), Event()
    expected = plan(method)
    reviewed = call(api, "instrumentPlanReview", {"row": expected})
    checked = dummy.resolve(reviewed["program"]["internal"])
    count = checked.count
    if method == "eis":
        assert reviewed["nominalPoints"] == 4 and count == 3
        assert reviewed["frequencyHz"] == list(checked.positions())
        assert len(reviewed["synthesizedHz"]) == count
        assert not api.call(
            "instrumentPlanStart",
            dict(token=reviewed["token"], port="COM8", confirmed=True, paper={}, scope=reviewed["scope"]),
        )["ok"]
        assert api._session is None
        reviewed = call(api, "instrumentPlanReview", {"row": expected})
        spec = checked.from_adc(CAL)
        frames = tuple(waveform(spec, i + 1) for i in range(count))
    else:
        assert count == 5
        spec = checked.channel(COEFF, SECOND)
        frames = tuple(point(checked, angle=0.01 * i) for i in range(count))

    def driver(port, *, trace, received, ready, cancel, internal, **kw):
        assert port == "COM8" and dummy.resolve(internal) == checked
        trace.update(firmware=FW, dac=checked.verification(RATIO))
        ready(spec)
        for i, frame in enumerate(frames):
            if i == 2:
                pause.set()
                while not release.wait(0.01) and not cancel():
                    pass
            if cancel():
                break
            received(frame, 2 * (i + 1))
        trace.update(
            closed=True, exit_sequence="sent", series=dict(state="cancelled" if cancel() else "complete")
        )

    monkeypatch.setattr(dummy, "acquire", driver)
    try:
        start = call(
            api,
            "instrumentPlanStart",
            dict(
                token=reviewed["token"],
                port="COM8",
                confirmed=True,
                paper={},
                scope=reviewed["scope"],
                acceptNativeFrequencyGrid=method == "eis",
            ),
        )
        run = api._session
        assert pause.wait(3), run.error
        live = call(api, "poll")
        assert live["points"] == 2 and live["frame"] and not live["capture"]["issue"]
        if not stop:
            release.set()
            run.thread.join(4)
        terminal = call(api, "end", dict(record=start["record"]))
        n = 2 if stop else count
        assert terminal["state"] == ("stopped" if stop else "complete") and terminal["points"] == n
        items, options, state = sessions.load(run.path)
        assert state == terminal["state"]
        for name, data in items:
            assert name.metadata["核对的实验方案"]["row"] == expected and name.frames == frames[:n]
            assert len(data[1]) == n and "采样间隔 / s" not in name.metadata
        if method == "eis":
            assert items[0][0].metadata["核对的实验方案"]["frequencyHz"] == reviewed["frequencyHz"]
            np.testing.assert_array_equal(items[0][1][3], reviewed["frequencyHz"][:n])
        assert call(api, "restore", start["record"])[2] == state
    finally:
        release.set()
        api._shutdown()


testbench = test_instrument.bench


def test_editor_ocpt_alert_and_raw_reopen(testbench):
    from voltlab.workflow.pipeline import prepare

    api, args = testbench
    row = plan("ocp")
    for scope in ("internal-resistor-only", "detached-input-only"):
        info = call(api, "instrumentPlanReview", {"row": row})
        assert info["scope"] == "detached-input-only"
        assert not api.call(
            "instrumentPlanStart",
            dict(token=info["token"], port="COM8", confirmed=True, paper={}, scope=scope),
        )["ok"]
        assert api._session is None
    info = call(api, "instrumentPlanReview", {"row": row})
    start = call(
        api,
        "instrumentPlanStart",
        dict(
            token=info["token"],
            port="COM8",
            confirmed=True,
            paper={},
            scope=info["scope"],
            acceptAlertOnly=True,
        ),
    )
    assert args["ready"].wait(3), api._session.error
    live = call(api, "poll")
    assert live["points"] == 4 and live["frame"] and not api._session.stop.is_set()
    args["release"].set()
    api._session.thread.join(3)
    complete = call(api, "end", dict(record=start["record"]))
    assert complete["state"] == "complete" and complete["points"] == 12
    [(trace, data)], opts, state = sessions.load(api._session.path)
    assert trace.metadata["核对的实验方案"]["row"] == row and trace.metadata["未记录参比"] is True
    assert opts["basis"] == "original" and not opts.get("shift") and state == "complete"
    assert any("仅提醒" in m for m in prepare([(trace, data)], opts).checks)
    assert call(api, "restore", start["record"])[2] == "complete"


def test_editor_ecn_detached_actual_decoder(monkeypatch, tmp_path):
    from tests.acquisition.test_noise_input import e, wire
    from voltlab.workflow.pipeline import prepare

    api = Api()
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM8"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    port, spec, raw = wire(monkeypatch, e.CurrentInput(0.25, 40))
    try:
        row = plan("ecn")
        offer = call(api, "instrumentPlanReview", {"row": row})
        start = call(
            api,
            "instrumentPlanStart",
            dict(token=offer["token"], port="COM8", confirmed=True, paper={}, scope=offer["scope"]),
        )
        run = api._session
        run.thread.join(4)
        terminal = call(api, "end", dict(record=start["record"]))
        assert terminal["state"] == "complete" and terminal["points"] == 40
        [(trace, data)], opts, state = sessions.load(run.path)
        assert state == "complete" and trace.metadata["断夹电流输入"]
        assert trace.metadata["核对的实验方案"]["row"] == row
        assert prepare([(trace, data)], opts).noise["detached"] and port.stops == 2 and not port.steps
        assert call(api, "restore", start["record"])[2] == "complete"
    finally:
        api._shutdown()


def test_editor_cp_we1_scope_complete_and_reopen(monkeypatch, tmp_path):
    from tests.fixtures.we1 import saved_driver, simulate, synthetic
    from voltlab.acquisition import we1_check

    api = Api()
    monkeypatch.setattr(sessions, "home", lambda: tmp_path)
    monkeypatch.setattr(capture, "candidates", lambda: ["COM3"])
    monkeypatch.setattr(capture.device_gate, "blocked", lambda _: False)
    # Exercise the retained fallback only when the new Windows plan routes
    # are absent. The merged common external path is verified separately.
    monkeypatch.delitem(capture.COMMANDS, "instrumentWe1PlanReview", raising=False)
    monkeypatch.delitem(capture.COMMANDS, "instrumentWe1PlanStart", raising=False)
    row = plan("cp")
    original = synthetic(simulate(monkeypatch), "CP", True)
    monkeypatch.setattr(we1_check, "acquire", saved_driver(original))
    try:
        offer = call(api, "instrumentPlanReview", {"row": row})
        assert offer["scope"] == "we1-dummy-only" and offer["program"]["points"] == 50
        assert not api.call(
            "instrumentPlanStart",
            dict(
                token=offer["token"],
                port="COM3",
                confirmed=True,
                paper={},
                scope="internal-resistor-only",
            ),
        )["ok"]
        assert api._session is None
        offer = call(api, "instrumentPlanReview", {"row": row})
        start = call(
            api,
            "instrumentPlanStart",
            dict(token=offer["token"], port="COM3", confirmed=True, paper={}, scope=offer["scope"]),
        )
        run = api._session
        run.thread.join(4)
        terminal = call(api, "poll")
        assert terminal["state"] == "complete" and terminal["frame"] and terminal["points"] == 50
        [(trace, data)], opts, state = sessions.load(run.path)
        assert trace.metadata["WE1 原始记录"] == original and opts["plannedDeviceCheck"]["row"] == row
        assert opts["plannedDeviceCheck"]["scope"] == "we1-dummy-only" and not opts.get("ref")
        assert state == "complete" and call(api, "restore", start["record"])[2] == state
    finally:
        api._shutdown()


@pytest.mark.parametrize(
    "method,change",
    [
        ("eis", {"amp": "10"}),
        ("eis", {"avgHigh": "2"}),
        ("eis", {"high": "13001"}),
        ("impe", {"zcycles": "2"}),
        ("ecn", {"signal": "both"}),
        ("ecn", {"gain": "10"}),
        ("cp", {"current": "0.02"}),
        ("cp", {"lowT": "0.100001"}),
        ("cp", {"switch": "potential"}),
        ("step", {"steps": "0.0051:0.1,-0.005:0.15"}),
        ("step", {"electrode": "off"}),
        ("cc", {"fast": "0.006"}),
        ("scv", {"sample": "0.0100001"}),
        ("tafel", {"hold": "1"}),
    ],
)
def test_additional_unrepresented_fields_refuse_before_enumeration(monkeypatch, method, change):
    api = Api()
    monkeypatch.setattr(capture, "candidates", lambda: pytest.fail("must not enumerate"))
    row = plan(method)
    row["fields"].update(change)
    assert not api.call("instrumentPlanReview", {"row": row})["ok"] and api._session is None
