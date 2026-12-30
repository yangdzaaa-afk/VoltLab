"""Execute trial_batch.js with an offline DOM/bridge double to verify gate UI routing."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/trial_batch.js"

HARNESS = r"""
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
const ctx = vm.createContext({assert,setTimeout,clearTimeout})
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
vm.runInContext(`
  class Element {
    constructor(tag, text='') {
      this.tag=tag; this.textContent=text; this.children=[]; this.isConnected=false
      this.inert=false; this.hidden=false; this.classList={toggle(){}}
    }
    append(...items){ for(const n of items){this.children.push(n);n.isConnected=true} }
    setAttribute(){}
  }
  const controls=Object.fromEntries(['options','batchNow','live','finish','hint'].map(k=>[k,new Element('control')]))
  const modal=new Element('dialog')
  const modalObservers=new Set()
  class MutationObserver {
    constructor(callback){this.callback=callback}
    observe(){modalObservers.add(this)}
    disconnect(){modalObservers.delete(this)}
  }
  let modalOpen=false
  Object.defineProperty(modal,'open',{
    get(){return modalOpen},
    set(value){
      const changed=modalOpen!==value;modalOpen=value
      if(changed)Promise.resolve().then(()=>{
        for(const observer of [...modalObservers])observer.callback()
      })
    }
  })
  modal.open=false
  modal.listeners=new Set()
  modal.addEventListener=(name,fn)=>modal.listeners.add(fn)
  modal.removeEventListener=(name,fn)=>modal.listeners.delete(fn)
  modal.close=()=>{
    if(!modal.open)return
    modal.open=false
    // Native close is queued after the click handler.
    Promise.resolve().then(()=>{for(const fn of [...modal.listeners])fn()})
  }
  const body=new Element('body')
  controls.box=modal
  const document={body}
  function findId(n,id){
    if(n.id===id)return n
    for(const c of n.children){const hit=findId(c,id);if(hit)return hit}
  }
  const $=id=>controls[id]||findId(modal,id)||findId(controls.live,id)
  const el=(tag,text='')=>new Element(tag,text)
  const btn=(label,fn)=>{const b=el('button',label);b.click=()=>guard(fn);return b}
  const select=pairs=>{const s=el('select');s.value=String(pairs[0][0]);return s}
  const dialog=(title,nodes)=>{modal.children=[];modal.append(...nodes);modal.open=true;modal.title=title}
  const text=(id,s)=>$(id).textContent=s
  const status=()=>{}
  const errors=[]
  const issue=e=>errors.push(e.message)
  const guard=async fn=>{try{return await fn()}catch(e){issue(e)}}
  const paper=()=>({})
  class FormData extends Map{constructor(){super()}}
  let playing=false,files=[],view='wave',serial=0,timer
  const payload=()=>({})
  const modeName=m=>m
  const freeze=v=>{playing=v}
  const queue=[{name:'a'},{name:'b'}]
  const batches={details:async()=>{}}
  const calls=[]
  let generation=0,position=0,done=0,presented=0
  const signalInput={
    present:async()=>{presented++;playing=true;modal.close()},
    finish:()=>{playing=false}
  }
  function makeGate(){
    return {key:'group'+generation,index:position,token:'tok'+generation+position,
      sample:position?'b':'a',instruction:'准备下一项'}
  }
  const api=async(cmd,p)=>{
    calls.push([cmd,p])
    if(cmd==='trialReview'){
      generation++;position=0;done=0
      return {key:'group'+generation,steps:['a','b'].map(sample=>({
        state:'pending',sample,type:'i-t',kind:'t',count:20,channels:1,lengths:[20],
        labels:['主通道'],choices:['raw'],mode:'raw',waitBefore:'prepare'
      }))}
    }
    if(cmd==='batchConfirm')return
    if(cmd==='trialNext'){
      const waiting=makeGate()
      if(!p.waitAck)return {index:position,waiting}
      assert.equal(p.key,waiting.key)
      assert.equal(p.waitAck.index,waiting.index)
      assert.equal(p.waitAck.token,waiting.token)
      return {index:position,options:{sample:waiting.sample}}
    }
    if(cmd==='batchFinish'){
      position++;done++
      return {state:done===2?'complete':'running',done,total:2}
    }
    if(cmd==='batchStop')return {state:'stopped',done,total:2}
    throw Error('unknown command '+cmd)
  }
  const count=cmd=>calls.filter(c=>c[0]===cmd).length
  const settle=()=>new Promise(r=>setTimeout(r,0))
`,ctx)
;(async()=>{
  await vm.runInContext(`(async()=>{
    await trialQueue.open()
    await $('startTrials').click()
    assert(trialQueue.active)
    assert.equal(modal.title,'等待人工确认')
    assert.equal(presented,0)
    assert.equal(count('trialNext'),1)
    // Stale close event cannot stop the currently visible waiting prompt.
    for(const fn of [...modal.listeners])fn()
    await settle()
    assert.equal(count('batchStop'),0)
    // Closing is expressly a stop, never an implicit continue.
    modal.close()
    await settle()
    assert.equal(count('batchStop'),1)
    assert(!trialQueue.active)
    assert.equal(presented,0)
    assert.equal(count('trialNext'),1)
    assert(!body.inert)

    // Resume/new group requires a fresh explicit acknowledgement.
    await trialQueue.open()
    await $('startTrials').click()
    const proceed=$('trialWaitContinue')
    await proceed.click()
    await settle()
    assert.equal(presented,1)
    assert.equal(count('batchStop'),1)
    assert(trialQueue.active && playing)
    const nextCalls=count('trialNext')
    await proceed.click() // late duplicate from a detached button
    assert.equal(count('trialNext'),nextCalls)
    // Completing the first row automatically reaches the second gate,
    // not the underlying signal presentation. Body is not left inert.
    await trialQueue.finish({state:'complete'})
    assert(trialQueue.active && !playing)
    assert(!body.inert)
    assert.equal(presented,1)
    assert.equal(modal.title,'等待人工确认')
    assert.equal(count('trialNext'),nextCalls+1)
    await $('trialWaitStop').click()
    await settle()
    assert(!trialQueue.active)
    assert.equal(presented,1)
    assert.equal(count('batchStop'),2)
    assert(controls.live.textContent.includes('1 / 2'))
    assert.equal(errors.length,0)
  })()`,ctx)
})().catch(e=>{console.error(e);process.exitCode=1})
"""


@pytest.mark.skipif(not NODE, reason="Node.js required for offline UI behavior proof")
def test_wait_ui_does_not_start_before_explicit_ack_and_can_stop():
    subprocess.run([NODE, "-e", HARNESS, str(SCRIPT)], check=True, timeout=15)


@pytest.mark.skipif(not NODE, reason="Node.js required for offline UI behavior proof")
def test_wait_ui_stops_even_when_webview_defers_native_close_event():
    harness = HARNESS.replace(
        "Promise.resolve().then(()=>{for(const fn of [...modal.listeners])fn()})",
        "// A hidden WebView2 may defer this native close event indefinitely.",
    )
    assert harness != HARNESS
    subprocess.run([NODE, "-e", harness, str(SCRIPT)], check=True, timeout=15)


QUEUE_SCRIPT = SCRIPT.with_name("sequence.js")
QUEUE_HARNESS = r"""
const assert=require('node:assert/strict')
const vm=require('node:vm')
const ctx=vm.createContext({assert})
vm.runInContext(require('node:fs').readFileSync(process.argv[1],'utf8'),ctx)
vm.runInContext(`
  function el(tag,t=''){
    return {tag,textContent:t,children:[],append(...xs){this.children.push(...xs)},
      setAttribute(){},classList:{toggle(){}}}
  }
  function btn(t,fn){return {...el('button',t),click:()=>guard(fn)}}
  function line(t,n){const d=el('div',t);d.append(n);return d}
  const controls={
    name:{value:'unsaved draft'},enqueue:el('button'),save:el('button'),
    trialQueue:el('button'),total:el('span'),
    box:{open:false,close(){this.open=false}},
    queue:{rows:[],set innerHTML(v){this.rows=[]},insertRow(){
      const r={cells:[],insertCell(){const c=el('td');this.cells.push(c);return c}}
      this.rows.push(r);return r
    }}
  }
  const $=id=>controls[id]||find(controls.box.children||[],n=>n.id===id)
  function find(nodes,p){
    for(const n of nodes){if(p(n))return n; const child=find(n.children||[],p);if(child)return child}
  }
  function dialog(title,nodes){ controls.box.open=true;controls.box.children=nodes }
  const errors=[]
  async function guard(fn){try{return await fn()}catch(e){errors.push(e.message)}}
  let tech='it',edit=1,legacyFields=null,macroOrigin={original:'keep'}
  const origin=macroOrigin
  let pendingScale=false,queue=[
    {tech:'cv',name:'first',fields:{ei:'0.2'}},
    {tech:'it',name:'second',fields:{ei:'0.4'}}
  ]
  const projectMenu={check(){}}
  const code=k=>k
  const nextPlanName=()=>tech+'-1'
  const setPlanName=name=>controls.name.value=name
  const refreshPlanName=()=>controls.name.value
  const time=v=>String(v)
  const text=(id,s)=>controls[id].textContent=s
  const status=()=>{}
  const confirmations=[]
  const rememberConfirmedPlan=async draft=>confirmations.push(draft)
  const currentDraft={tech:'it',name:'second changed',fields:{ei:'0.5'}}
  const row=()=>({...currentDraft})
  const api=async(cmd,rows)=>{
    assert.equal(cmd,'queue')
    return rows.map(r=>({note:'condition',duration:2}))
  }
  function button(t){return find(controls.box.children,n=>n.tag==='button'&&n.textContent===t)}
`,ctx)
;(async()=>{
  await vm.runInContext(`(async()=>{
    // Setting the waiting instruction must not lose an unsaved editor draft.
    editWaiting(queue,1)
    $('waitBeforeNote').value='换样品'
    await button('保存等待').click()
    assert.equal(queue[1].waitBefore,'换样品')
    assert.equal(queue[0].waitBefore,undefined)
    assert.equal(edit,1)
    assert.equal(macroOrigin,origin)
    assert.equal($('name').value,'unsaved draft')
    assert.equal($('enqueue').textContent,'保存修改')
    assert.equal(confirmations.length,0)
    // Editing the existing experiment preserves the row's waiting gate.
    await submit()
    assert.equal(queue[1].waitBefore,'换样品')
    assert.equal(queue[1].name,'second changed')
    assert.equal(queue[1].fields.ei,'0.5')
    assert.equal(confirmations.length,1)
    // Reordering moves the whole row and its waiting instruction.
    const up=controls.queue.rows[1].cells[4].children.find(n=>n.textContent==='↑')
    await up.click()
    assert.equal(queue[0].name,'second changed')
    assert.equal(queue[0].waitBefore,'换样品')
    // Removing the wait is explicit and does not delete the experiment.
    editWaiting(queue,0)
    await button('取消此等待').click()
    assert.equal(queue.length,2)
    assert.equal(queue[0].waitBefore,undefined)
    assert.equal(queue[0].fields.ei,'0.5')
    // A dialog left open for an old queue cannot modify a different row.
    editWaiting(queue,0)
    $('waitBeforeNote').value='stale'
    queue=queue.slice()
    await button('保存等待').click()
    assert.equal(queue[0].waitBefore,undefined)
    assert(errors[0].includes('已变化'))
    // Changing only wait metadata/reordering does not confirm experiment conditions.
    assert.equal(confirmations.length,1)
  })()`,ctx)
})().catch(e=>{console.error(e);process.exitCode=1})
"""


@pytest.mark.skipif(not NODE, reason="Node.js required for offline UI behavior proof")
def test_queue_wait_editor_persists_instruction_and_preserves_current_draft():
    subprocess.run([NODE, "-e", QUEUE_HARNESS, str(QUEUE_SCRIPT)], check=True, timeout=15)
