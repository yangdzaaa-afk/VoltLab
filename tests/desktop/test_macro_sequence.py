"""Synthetic CHI text through the desktop bridge and ordinary sample queue."""

import struct

import pytest

from tests.desktop.test_device_sequence import api as api
from tests.desktop.test_device_sequence import confirmed, finished, gate, next_, ok
from tests.desktop.test_sample_sequence import sample as sample
from voltlab.desktop import dialogs
from voltlab.desktop.controllers import device_sequence
from voltlab.workflow import sessions, worklist


@pytest.mark.parametrize("stop", [False, True])
def test_macro_conversion_requires_explicit_start_and_wait(api, sample, monkeypatch, tmp_path, stop):
    calls, rows = sample
    source = tmp_path / ("synthetic.txt" if stop else "synthetic.mcr")
    raw = b"tech:i-t\nei=.25\nsi=.1\nst=1.2\nqt=0\nsens=.001\nabortq=.000003\nrun\nsave=a\nnoabort\ndelay=4\nrun\nsave=b"
    source.write_bytes(raw if stop else struct.pack("<I", len(raw)) + raw)
    monkeypatch.setattr(dialogs, "open_files", lambda _: [source])
    report = ok(api, "readMacro", dict(ref=rows[0]["ref"], area="0.25"))
    previews = [r["row"] for r in report["runs"]]
    assert not api.call("deviceQueueReview", dict(title="preview", samples=previews))["ok"]
    clock = [0]
    monkeypatch.setattr(device_sequence, "monotonic_ns", lambda: clock[0])
    plans = [r["plan"] for r in report["runs"]]
    rows[:] = [{k: v for k, v in plan.items() if k != "delayBeforeS"} for plan in plans]
    assert rows[1]["fields"]["charge"] == ""
    assert ok(api, "queue", plans)[1]["delayBeforeS"] == 4
    review = ok(api, "deviceQueueReview", dict(title="test", samples=plans))
    assert review["steps"][1]["delayBeforeS"] == 4
    with pytest.raises(AssertionError, match="确认"):
        confirmed(api, review)
    p = ok(
        api,
        "deviceQueueConfirm",
        dict(
            key=review["key"],
            port=review["port"],
            firstScope="sample",
            confirmed=True,
            recoveryConfirmed=False,
            acceptChargeEndpoint=True,
        ),
    )
    assert not calls
    _, result = finished(api, p, next_(api, p))
    assert result["state"] == "running"
    first = worklist.load(review["key"])["steps"][0]
    assert sessions.describe(worklist.record_path(first))["points"] == 4
    wait = next_(api, p)
    assert wait["countdown"]["remainingMs"] == 4000 and len(calls) == 1
    clock[0] += 3_999_999_999
    assert ok(api, "deviceQueueCurrent", p)["countdown"] == {"remainingMs": 1}
    assert not api.call("deviceQueueAdvance", dict(p, delayAck="early"))["ok"]
    if stop:
        assert ok(api, "deviceQueueStop", dict(p, record=None))["done"] == 1
        assert not api.call("deviceQueueAdvance", p)["ok"] and len(calls) == 1
    else:
        clock[0] += 1
        timer = ok(api, "deviceQueueCurrent", p)["countdown"]
        assert timer["remainingMs"] == 0 and len(calls) == 1
        _, result = finished(api, p, next_(api, p, delayAck=timer["token"]))
        assert result["state"] == "complete" and len(calls) == 2
        last = worklist.load(review["key"])["steps"][1]
        assert sessions.describe(worklist.record_path(last))["points"] == 12


def test_macro_ui_only_appends_reviewed_designs():
    import json
    import subprocess
    from pathlib import Path

    from voltlab.experiments.macro_import import parse_macro

    report = parse_macro(
        b"tech:i-t\nabortigt=.1\nrun\nnoabort\ndelay=3\nrun",
        "test.txt",
        {"kind": "total", "offset": "0.3"},
    )
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/macro.js"
    js = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert/strict')
const report = JSON.parse(fs.readFileSync(0,'utf8')), nodes = [], calls = []
function el(tag,textContent) {
  const n = {tag,textContent,rows:[],classList:{toggle(){}},append(){},replaceChildren(){},
    insertRow(){const r=el('tr');this.rows.push(r);return r},insertCell(){return el('td')}}
  nodes.push(n)
  return n
}
const byId = id => nodes.find(n => n.id === id)
const ctx = vm.createContext({pendingScale:false, queue:[], structuredClone, el,
  api: async cmd => {assert.equal(cmd,'readMacro');return report},
  planConditions:()=>({}),code:t=>t,choices:{},time:String,line:el,fieldName:(t,k)=>k,
  btn:(text,onclick)=>Object.assign(el('button',text),{onclick}),
  dialog(){},switchView(){},status(){},$:()=>({close(){}}),replace:rows=>calls.push(rows)})
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
;(async()=>{
  await ctx.importMacro()
  const convert = byId('macroConvert')
  assert(convert.disabled && !byId('macroAppend').disabled)
  const first = nodes.find(n=>n.type==='checkbox')
  first.checked=false; first.onchange()
  assert(!convert.disabled && !calls.length)
  byId('review_it_qt').value='7'
  await convert.onclick()
  assert.equal(calls.length,1)
  assert.equal(calls[0].length,1)
  const plan=calls[0][0]
  assert(!('macro' in plan))
  assert.equal(plan.fields.qt,'7')
  assert.equal(plan.delayBeforeS,3)
  assert.notEqual(report.runs[1].row.fields.qt,'7')
})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run(
        ["node", "-e", js, str(script)], input=json.dumps(report).encode(), check=True, timeout=10
    )


def test_delay_recovery_restarts_timer_then_requires_manual_ack(api, sample, monkeypatch):
    calls, rows = sample
    rows[:] = [dict(rows[0], waitBefore="核对样品")]
    plans = [dict(rows[0], delayBeforeS=2)]
    clock = [0]
    monkeypatch.setattr(device_sequence, "monotonic_ns", lambda: clock[0])
    offline = ok(api, "trialReview", dict(title="offline", rows=plans))
    assert "延时" in offline["errors"][0]["message"]
    g = ok(api, "deviceQueueReview", dict(title="delay", samples=plans))
    p = confirmed(api, g)
    assert next_(api, p)["countdown"]["remainingMs"] == 2000
    clock[0] += 2_000_000_000
    stale = ok(api, "deviceQueueCurrent", p)["countdown"]["token"]
    assert ok(api, "deviceQueueStop", dict(p, record=None))["done"] == 0
    resumed = ok(api, "deviceQueueReview", dict(parent=g["key"]))
    assert resumed["steps"][0]["delayBeforeS"] == 2
    assert not api.call("deviceQueueAdvance", dict(p, delayAck=stale))["ok"]
    new = confirmed(api, resumed)
    assert next_(api, new)["countdown"]["remainingMs"] == 2000
    clock[0] += 2_000_000_000
    assert not api.call("deviceQueueAdvance", dict(new, delayAck=stale))["ok"]
    token = ok(api, "deviceQueueCurrent", new)["countdown"]["token"]
    hold = next_(api, new, delayAck=token)
    assert hold["waiting"]["instruction"] == "核对样品" and not calls
    assert not api.call("deviceQueueAdvance", dict(new, delayAck=token))["ok"]
    _, result = finished(api, new, gate(api, new, hold))
    assert result["state"] == "complete" and len(calls) == 1


@pytest.mark.parametrize("jump", [-1, 6_000_000_000])
def test_delay_clock_fault_stops_without_dispatch(api, sample, monkeypatch, jump):
    calls, rows = sample
    clock = [0]
    monkeypatch.setattr(device_sequence, "monotonic_ns", lambda: clock[0])
    plans = [dict(rows[0], delayBeforeS=1)]
    g = ok(api, "deviceQueueReview", dict(title="clock", samples=plans))
    p = confirmed(api, g)
    assert next_(api, p)["countdown"]
    clock[0] += jump
    assert not api.call("deviceQueueCurrent", p)["ok"]
    assert worklist.load(g["key"])["state"] == "stopped"
    assert not api.call("deviceQueueAdvance", p)["ok"] and not calls


def test_foreground_delay_cancel_dismiss_and_completion():
    import subprocess
    from pathlib import Path

    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/device_queue.js"
    js = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict')
const script=fs.readFileSync(process.argv[1],'utf8')
async function exercise(mode){
  let tick,close,reply,starts=0,stops=0,reads=0
  const nodes=[],errors=[]
  const el=(tag,textContent)=>{const n={tag,textContent,isConnected:true,append(){}};nodes.push(n);return n}
  const modal={open:false,addEventListener(k,f){close=f},removeEventListener(){close=null},
    close(){this.open=false;return close?.()}}
  const ctx=vm.createContext({
    playing:false,watching:false,files:[],view:'wave',payload:()=>({}),el,
    btn:(t,f)=>Object.assign(el('button',t),{click:f}),line:el,$:()=>modal,
    dialog:()=>modal.open=true,guard:f=>f(),issue:e=>errors.push(e),text(){},status(){},
    MutationObserver:class{observe(){} disconnect(){}},
    setTimeout:(f,ms)=>{assert(ms<=1000);tick=f;return 1},clearTimeout:()=>tick=null,
    signalInput:{present:async()=>starts++},
    api:async(cmd,p)=>{
      if(cmd==='deviceQueueReview')return {key:'q',port:'COM3',steps:[{state:'pending',
        scope:'internal-resistor-only',delayBeforeS:2,plan:{program:{points:2},row:{name:'x',fields:{}}}}]}
      if(cmd==='deviceQueueConfirm')return {key:'q',index:0,permit:'test'}
      if(cmd==='deviceQueueAdvance'){
        if(!p.delayAck)return {countdown:{remainingMs:2000}}
        assert.equal(p.delayAck,'ready');return {record:'a'}
      }
      if(cmd==='deviceQueueCurrent'){
        if(!reads++)return {countdown:{remainingMs:1000}}
        if(mode==='fault')throw Error('offline')
        return new Promise(resolve=>reply=()=>resolve({countdown:{remainingMs:0,token:'ready'}}))
      }
      if(cmd==='deviceQueueStop'){assert.equal(p.record,null);stops++;return {}}
      throw Error(cmd)
    }
  })
  vm.runInContext(script,ctx)
  const queue=vm.runInContext('deviceQueue',ctx)
  await queue.open({key:'old'})
  const button=t=>nodes.find(n=>n.tag==='button'&&n.textContent===t)
  const check=nodes.find(n=>n.type==='checkbox')
  check.checked=true;check.onchange()
  await button('开始已核对的台架序列').click()
  const label=nodes.find(n=>n.textContent==='剩余 2 s')
  assert(label && !starts)
  await tick()
  assert.equal(label.textContent,'剩余 1 s')
  const pending=tick()
  if(mode==='stop')await button('停止序列').click()
  if(mode==='dismiss')await modal.close()
  reply?.()
  await pending
  assert.equal(starts,mode==='go'?1:0)
  assert.equal(stops,mode==='go'?0:1)
  assert.equal(errors.length,mode==='fault'?1:0)
  assert.equal(queue.active,mode==='go')
}
;(async()=>{for(const mode of ['go','stop','dismiss','fault'])await exercise(mode)})()
  .catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run(["node", "-e", js, str(script)], check=True, timeout=10)
