"""Run the actual foreground UI dispatch with no instrument or browser I/O."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_queue_ui_cannot_advance_from_picker_or_wait_without_consent():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for the actual script")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/device_queue.js"
    js = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict')
const calls=[],seen=[],errors=[];let box={open:true,addEventListener(){},removeEventListener(){}},elements=[]
const make=(tag,textContent='')=>{let o={tag,textContent,isConnected:true,children:[],append(...v){this.children.push(...v)}};elements.push(o);return o}
const k='key',i='internal-resistor-only',e='external-we1-only',s0={name:'i',tech:'it'},s1={name:'c',tech:'cp'}
const ctx={queue:[s0,s1],playing:false,watching:false,files:[],view:'wave',el:make,btn:(t,f)=>{const b=make('button',t);b.click=f;return b},line:(t,v)=>{const p=make('line',t);p.control=v;return p},
 select:(rows)=>Object.assign(make('select'),{value:rows[1][0]}),dialog:(title,parts)=>{box.open=true;box.parts=parts;box.title=title},
 $:()=>box,payload:()=>({}),status:()=>{},text:()=>{},issue:x=>errors.push(''+x),guard:f=>f(),MutationObserver:class{observe(){} disconnect(){}},
 signalInput:{present:async v=>seen.push(v.record),finish:()=>{}},
 api:async (cmd,p)=>{
 calls.push([cmd,p])
 if(cmd==='instrumentPlanTargets')return p.method==='cp'?[e]:[i,e]
 if(cmd==='instrumentInfo')return {ports:['COM3'],blockedPorts:[]}
 if(cmd==='deviceQueueReview'){assert.deepEqual(Array.from(p.steps,s=>s.scope),[i,e]);return{key:k,port:'COM3',steps:p.steps.map(s=>({scope:s.scope,state:'pending',plan:{row:s.row,raw:{},program:{points:4}}}))}}
 if(cmd==='deviceQueueConfirm'){assert(p.confirmed&&p.port==='COM3'&&p.firstScope===i);return{key:k,index:0,permit:'p0'}}
 if(cmd==='deviceQueueAdvance'){
 if(p.index===0){assert(p.permit==='p0');return {record:'a.vlt'}}
 assert(p.index===1&&p.permit==='p1')
 if(!p.waitAck)return {waiting:{index:1,token:'w2',instruction:'接线'},scope:e,port:'COM3'}
 assert(p.confirmed&&p.scope===e&&p.port==='COM3'&&p.waitAck.token==='w2');return {record:'b.vlt'}
 }
 if(cmd==='deviceQueueFinish'){assert(p.record===(p.index?'b.vlt':'a.vlt'));return p.index?{state:'complete',done:2}:{state:'running',index:1,permit:'p1'}}
 throw Error(cmd)
 }}
vm.createContext(ctx);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
const jq=()=>vm.runInContext('deviceQueue',ctx),button=t=>elements.find(x=>x.tag==='button'&&x.textContent===t)
;(async()=>{await jq().open();assert.equal(calls.filter(c=>c[0].includes('Advance')).length,0)
 await button('核对全部步骤，不启动').click();const start=button('开始已核对的台架序列');assert(start.disabled);await start.click();assert(!seen.length)
 let check=elements.filter(n=>n.type==='checkbox').at(-1);check.checked=true;check.onchange();await start.click();assert.deepEqual(seen,['a.vlt'])
 await jq().finish({state:'complete'});assert.equal(box.title,'等待确认');assert.deepEqual(seen,['a.vlt'])
 assert.equal(box.parts[0].textContent,'下一项 2 / 2 · c · COM3');assert.equal(box.parts[1].textContent,'接线')
 assert(button('停止序列'))
 const go=button('确认接线并继续');assert(go.disabled);await go.click();assert.deepEqual(seen,['a.vlt'])
 check=elements.filter(n=>n.type==='checkbox').at(-1);check.checked=true;check.onchange();await go.click();assert.deepEqual(seen,['a.vlt','b.vlt'])
 await go.click();assert.deepEqual(seen,['a.vlt','b.vlt'])
 await jq().finish({state:'complete'});assert.equal(jq().active,false);assert.equal(errors.length,0)
 })().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", js, str(script)], check=True, timeout=12)


def test_variable_be_and_native_eis_grid_are_explicit_before_auto_advance():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for the actual script")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/device_queue.js"
    js = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict')
const calls=[],seen=[],errors=[],elements=[];const box={open:true,addEventListener(){},removeEventListener(){}}
const make=(tag,textContent='')=>{let o={tag,textContent,isConnected:true,children:[],append(...v){this.children.push(...v)}};elements.push(o);return o}
const scope='external-we1-only',key='be-eis',be={name:'be',tech:'be'},eis={name:'eis',tech:'eis'},last={name:'unreached',tech:'be'}
const bePlan=row=>({row,raw:{charge:'0.00000015'},program:{points:null,ending:'host-be-threshold',endpointGuardPoints:20,endpointGuardSeconds:4},ending:'host-be-threshold'})
const eisPlan={row:eis,raw:{low:0.1,high:100},program:{points:3},frequencyHz:[100,10,0.1],synthesizedHz:[100,10,0.1]}
const ctx={queue:[be,eis,last],playing:false,watching:false,files:[],view:'wave',el:make,btn:(t,f)=>{const b=make('button',t);b.click=f;return b},
 line:(t,v)=>{const o=make('line',t);o.control=v;return o},select:(rows)=>Object.assign(make('select'),{value:rows[1][0]}),
 dialog:(title,parts)=>{box.open=true;box.parts=parts;box.title=title},$:()=>box,payload:()=>({}),status:()=>{},text:()=>{},issue:x=>errors.push(''+x),
 guard:f=>f(),MutationObserver:class{observe(){} disconnect(){}},signalInput:{present:async v=>seen.push(v.record),finish:()=>{}},
 api:async(cmd,p)=>{
 calls.push([cmd,p])
 if(cmd==='instrumentPlanTargets')return [scope]
 if(cmd==='instrumentInfo')return {ports:['COM3'],blockedPorts:[]}
 if(cmd==='deviceQueueReview')return {key,port:'COM3',steps:[bePlan(be),eisPlan,bePlan(last)].map(plan=>({scope,state:'pending',plan}))}
 if(cmd==='deviceQueueConfirm'){assert(p.confirmed&&p.firstScope===scope);return {key,index:0,permit:'p0'}}
 if(cmd==='deviceQueueAdvance'){assert([0,1].includes(p.index));return {record:p.index?'eis.vlt':'be.vlt'}}
 if(cmd==='deviceQueueFinish'){assert(p.record==='be.vlt');return {state:'running',index:1,permit:'p1',done:1}}
 if(cmd==='deviceQueueStop'){assert(p.record==='eis.vlt');return {state:'stopped',done:1}}
 throw Error(cmd)}}
vm.createContext(ctx);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
const jq=()=>vm.runInContext('deviceQueue',ctx),button=t=>elements.find(x=>x.tag==='button'&&x.textContent===t)
;(async()=>{await jq().open();await button('核对全部步骤，不启动').click()
 assert(elements.some(x=>x.textContent.includes('实测截止（保护最多20点/4秒）')))
 assert(elements.some(x=>x.textContent.includes('实际原厂频率格 / Hz')&&x.textContent.includes('100, 10, 0.1')))
 assert(!elements.some(x=>x.textContent.includes('null 点')))
 const start=button('开始已核对的台架序列');await start.click();assert(!seen.length)
 const approve=elements.filter(x=>x.type==='checkbox').at(-1);approve.checked=true;approve.onchange();await start.click()
 assert.deepEqual(seen,['be.vlt'])
 await jq().finish({state:'complete'});assert.deepEqual(seen,['be.vlt','eis.vlt'])
 await jq().finish({state:'stopped',capture:{issue:'short window'}})
 assert.equal(jq().active,false);assert.deepEqual(seen,['be.vlt','eis.vlt'])
 assert(!calls.some(([cmd,p])=>cmd==='deviceQueueAdvance'&&p.index===2));assert.equal(errors.length,0)
})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", js, str(script)], check=True, timeout=12)


def test_impt_queue_needs_separate_timed_approval_before_auto_advance():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for actual foreground script")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/device_queue.js"
    js = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict')
const calls=[],seen=[],errors=[],elements=[];const box={open:true,addEventListener(){},removeEventListener(){}}
const make=(tag,textContent='')=>{let o={tag,textContent,isConnected:true,children:[],append(...v){this.children.push(...v)}};elements.push(o);return o}
const scope='external-we1-only',key='impt',timed={name:'timed',tech:'impt'},next={name:'next',tech:'it'},last={name:'last',tech:'it'}
const timedPlan={row:timed,raw:{zdt:'3',duration:'5'},program:{points:null,ending:'native-timed-window',endpointGuardPoints:20,endpointGuardSeconds:30},ending:'native-timed-window',spacingSeconds:3,durationSeconds:5,nominalPoints:2}
const simple=row=>({row,raw:{},program:{points:4}})
const ctx={queue:[timed,next,last],playing:false,watching:false,files:[],view:'wave',el:make,btn:(t,f)=>{const b=make('button',t);b.click=f;return b},
 line:(t,v)=>{const o=make('line',t);o.control=v;return o},select:(rows)=>Object.assign(make('select'),{value:rows[1][0]}),
 dialog:(title,parts)=>{box.open=true;box.parts=parts;box.title=title},$:()=>box,payload:()=>({}),status:()=>{},text:()=>{},issue:x=>errors.push(''+x),
 guard:f=>f(),MutationObserver:class{observe(){} disconnect(){}},signalInput:{present:async v=>seen.push(v.record),finish:()=>{}},
 api:async(cmd,p)=>{
 calls.push([cmd,p])
 if(cmd==='instrumentPlanTargets')return [scope]
 if(cmd==='instrumentInfo')return {ports:['COM3'],blockedPorts:[]}
 if(cmd==='deviceQueueReview')return {key,port:'COM3',steps:[timedPlan,simple(next),simple(last)].map(plan=>({scope,state:'pending',plan}))}
 if(cmd==='deviceQueueConfirm'){assert(p.confirmed&&p.acceptTimedEndpoint===true);return {key,index:0,permit:'p0'}}
 if(cmd==='deviceQueueAdvance'){assert([0,1].includes(p.index));return {record:p.index?'next.vlt':'impt.vlt'}}
 if(cmd==='deviceQueueFinish'){assert(p.record==='impt.vlt');return {state:'running',index:1,permit:'p1',done:1}}
 if(cmd==='deviceQueueStop'){assert(p.record==='next.vlt');return {state:'stopped',done:1}}
 throw Error(cmd)}}
vm.createContext(ctx);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
const jq=()=>vm.runInContext('deviceQueue',ctx),button=t=>elements.find(x=>x.tag==='button'&&x.textContent===t)
;(async()=>{await jq().open();await button('核对全部步骤，不启动').click()
 assert(elements.some(x=>x.textContent.includes('原厂定时（保护最多20窗/30秒）')))
 assert(elements.some(x=>x.textContent.includes('存点间隔 3 s')&&x.textContent.includes('逻辑时长 5 s')))
 assert(!elements.some(x=>x.textContent.includes('null 点')))
 const start=button('开始已核对的台架序列');assert(start.disabled)
 const checks=elements.filter(x=>x.type==='checkbox');assert.equal(checks.length,2)
 checks[0].checked=true;checks[0].onchange();assert(start.disabled);await start.click()
 assert(!calls.some(([k])=>k==='deviceQueueConfirm'))
 checks[1].checked=true;checks[1].onchange();assert(!start.disabled);await start.click()
 assert.deepEqual(seen,['impt.vlt'])
 await jq().finish({state:'complete'});assert.deepEqual(seen,['impt.vlt','next.vlt'])
 await jq().finish({state:'error',error:'stop'});assert.equal(jq().active,false)
 assert(!calls.some(([cmd,p])=>cmd==='deviceQueueAdvance'&&p.index===2));assert.equal(errors.length,0)
})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", js, str(script)], check=True, timeout=12)


def test_it_charge_queue_needs_separate_charge_approval_before_auto_advance():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for actual foreground script")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/device_queue.js"
    js = r"""
const fs=require('fs'),vm=require('vm'),assert=require('assert/strict')
const calls=[],seen=[],errors=[],elements=[];const box={open:true,addEventListener(){},removeEventListener(){}}
const make=(tag,textContent='')=>{let o={tag,textContent,isConnected:true,children:[],append(...v){this.children.push(...v)}};elements.push(o);return o}
const scope='external-we1-only',key='charge',timed={name:'charge',tech:'it'},next={name:'next',tech:'it'},last={name:'last',tech:'it'}
const timedPlan={row:timed,raw:{dt:'.1',duration:'1',charge:'0.00001'},program:{points:null,ending:'host-it-charge-or-time',maximumSamples:10,maximumDurationS:1,chargeLimitC:0.00001},ending:'host-it-charge-or-time',maximumSamples:10,maximumDurationS:1,chargeLimitC:0.00001}
const simple=row=>({row,raw:{},program:{points:4}})
const ctx={queue:[timed,next,last],playing:false,watching:false,files:[],view:'wave',el:make,btn:(t,f)=>{const b=make('button',t);b.click=f;return b},
 line:(t,v)=>{const o=make('line',t);o.control=v;return o},select:(rows)=>Object.assign(make('select'),{value:rows[1][0]}),
 dialog:(title,parts)=>{box.open=true;box.parts=parts;box.title=title},$:()=>box,payload:()=>({}),status:()=>{},text:()=>{},issue:x=>errors.push(''+x),
 guard:f=>f(),MutationObserver:class{observe(){} disconnect(){}},signalInput:{present:async v=>seen.push(v.record),finish:()=>{}},
 api:async(cmd,p)=>{
 calls.push([cmd,p])
 if(cmd==='instrumentPlanTargets')return [scope]
 if(cmd==='instrumentInfo')return {ports:['COM3'],blockedPorts:[]}
 if(cmd==='deviceQueueReview')return {key,port:'COM3',steps:[timedPlan,simple(next),simple(last)].map(plan=>({scope,state:'pending',plan}))}
 if(cmd==='deviceQueueConfirm'){assert(p.confirmed&&p.acceptChargeEndpoint===true);return {key,index:0,permit:'p0'}}
 if(cmd==='deviceQueueAdvance'){assert([0,1].includes(p.index));return {record:p.index?'next.vlt':'charge.vlt'}}
 if(cmd==='deviceQueueFinish'){assert(p.record==='charge.vlt');return {state:'running',index:1,permit:'p1',done:1}}
 if(cmd==='deviceQueueStop'){assert(p.record==='next.vlt');return {state:'stopped',done:1}}
 throw Error(cmd)}}
vm.createContext(ctx);vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
const jq=()=>vm.runInContext('deviceQueue',ctx),button=t=>elements.find(x=>x.tag==='button'&&x.textContent===t)
;(async()=>{await jq().open();await button('核对全部步骤，不启动').click()
 assert(elements.some(x=>x.textContent.includes('电量或最长时长截止')))
 assert(elements.some(x=>x.textContent.includes('累计值绝对值')&&x.textContent.includes('10 点')))
 assert(!elements.some(x=>x.textContent.includes('null 点')))
 const start=button('开始已核对的台架序列');assert(start.disabled)
 const checks=elements.filter(x=>x.type==='checkbox');assert.equal(checks.length,2)
 checks[0].checked=true;checks[0].onchange();assert(start.disabled);await start.click()
 assert(!calls.some(([k])=>k==='deviceQueueConfirm'))
 checks[1].checked=true;checks[1].onchange();assert(!start.disabled);await start.click()
 assert.deepEqual(seen,['charge.vlt'])
 await jq().finish({state:'complete'});assert.deepEqual(seen,['charge.vlt','next.vlt'])
 await jq().finish({state:'error',error:'stop'});assert.equal(jq().active,false)
 assert(!calls.some(([cmd,p])=>cmd==='deviceQueueAdvance'&&p.index===2));assert.equal(errors.length,0)
})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", js, str(script)], check=True, timeout=12)
