"""Exercise the shipped sequence menu with synthetic records and no device or WebView."""

import shutil
import subprocess
from pathlib import Path

import pytest


def test_public_sequence_history_and_source_bound_restore():
    node = shutil.which("node")
    if not node:
        pytest.skip("Node required for the UI script")
    script = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/worklist.js"
    js = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert/strict')
const make = (tag, textContent = '') => ({
  tag, textContent, children: [], append(...v){this.children.push(...v)},
  replaceChildren(...v){this.children=v}, classList:{toggle(){}}, setAttribute(){}, querySelector(){return {}},
})
const actions={}, opened=[], reviewed=[], sample={deviceQueue:true,source:'sample'}
const row={sample:'A',file:'item.vlt',mode:'raw',state:'stopped',shift:'',warnings:[]}
let group=null, nodes=[], title='', historyWindow=false, message='', liveHistory=false
const flatten=v=>v.flatMap(x=>[x,...flatten(x.children)])
const display=()=>[title,...nodes.map(x=>x.textContent)].join(' ')
const get=id=>nodes.find(x=>x.id===id)
const find=pattern=>nodes.find(x=>x.tag==='button'&&pattern.test(x.textContent))
const ctx={
  playing:false,watching:false,document:{body:{classList:{contains:()=>historyWindow}}},
  el:make,btn:(t,f)=>Object.assign(make('button',t),{click:f}),bind:(id,f)=>actions[id]=f,
  dialog:(name,body)=>{title=name;nodes=flatten(body)},$:()=>({open:false}),
  text:(id,s)=>{if(id==='live') message=s},historyList:()=>{liveHistory=true},
  restoreRecord:async ref=>opened.push(ref),deviceQueue:{open:g=>reviewed.push(g.key)},
  api:async cmd=>{
    if(cmd==='batchHistory') return group?[group]:[]
    if(cmd==='batchDetails') return group
    if(cmd==='batchSuggest') return {choices:[],modes:[['raw']]}
    if(cmd==='batchReview') return {steps:[{...row,warnings:['review']}],title:'x'}
    throw Error(cmd)
  },
  files:[],checked:()=>[0],ref:()=>null,view:'curve',paper:()=>({}),activeSteps:()=>[],
  select:()=>make('select'),Option:class{constructor(){return make('option')}},types:{E:'E'},
}
vm.createContext(ctx)
vm.runInContext(fs.readFileSync(process.argv[1],'utf8')+'\nbatches.attach()',ctx)
const inspect=async (origin,steps,changes={})=>{
  group={key:'k',title:'x',created:'',state:'incomplete',done:0,count:steps.length,
    ...origin,steps,...changes}
  await actions.batchHistory()
  await nodes.find(x=>x.className==='record').click()
}
;(async()=>{
  await actions.batchHistory()
  assert.doesNotMatch(display(),/回放|试读|配对/)
  await actions.batchFiles()
  assert.ok(get('batchImport'));assert.doesNotMatch(display(),/回放|试读|配对/)
  ctx.files=[['x','E',7,0,'CV']]
  await actions.batchFiles();await get('batchCheck').click()
  assert.ok(get('batchProcess'));assert.ok(!get('batchRun')&&!get('batchTime'))
  await assert.rejects(get('batchProcess').click(),/先核查差异/)
  for(const [origin,label] of [
    [{trial:true,source:'trial'},/模拟信号/],[{deviceQueue:true,source:'bench'},/台架记录/],
    [{source:'paired'},/文件配对/],[{deviceQueue:true,source:'unknown'},/来源未核实/],
  ]){
    await inspect(origin,[row])
    assert.match(display(),label)
    assert.ok(!find(/继续|续做|接着/))
    await find(/打开分析/).click()
    assert.equal(opened.pop(),row.file)
    if(origin.trial){
      // The currently running developer trial still has its own resume path.
      await vm.runInContext("batches.details('k')",ctx)
      assert.ok(get('resumeTrial'))
      await actions.batchHistory()
      await nodes.find(x=>x.className==='record').click()
      assert.ok(!get('resumeTrial'))
    }
  }
  await inspect({source:'analysis'},[row]);assert.ok(find(/接着处理/))
  const verified={...row,indexState:'stopped',recordState:'stopped',receipt:'verified',canOpen:true}
  const conflict={...row,indexState:'recording',recordState:'stopped',state:'error',
    receipt:'mismatch',canOpen:true,reviewIssue:'需复核'}
  const blocked={recoveryBlocked:true,indexState:'running'}
  await inspect(sample,[{...row,receipt:'invalid',canOpen:false},conflict],blocked)
  assert.match(display(),/索引 记录中.*VLT 中止.*需复核/)
  assert.match(display(),/按原方案新建/)
  assert.ok(!find(/续做|接着|打开分析/)&&!get('batchXlsx'))
  await find(/只读分析/).click()
  assert.deepEqual({...opened.pop()},{file:row.file,sequenceKey:'k',sequenceIndex:1})
  assert.match(message,/只读分析.*冲突/)
  await inspect(sample,[{...conflict,recordState:'complete',receipt:'missing'}],blocked)
  await find(/只读分析/).click()
  assert.match(message,/只读分析.*缺少请求报文/);assert.doesNotMatch(message,/流程已结束/)
  assert.ok(!find(/续做/))
  await inspect(sample,[{...verified,canOpen:false}])
  assert.ok(!find(/打开分析|只读分析/))
  await inspect(sample,[{...verified,recordState:'incomplete',state:'incomplete',receipt:'incomplete'}])
  assert.ok(find(/只读分析/));assert.match(display(),/无结束状态/)
  historyWindow=true
  await inspect(sample,[verified]);assert.ok(!find(/续做/))
  historyWindow=false
  await inspect(sample,[verified]);await find(/打开分析/).click();assert.match(message,/VLT 中止/)
  assert.deepEqual(reviewed,[])
  await find(/核对并续做/).click();assert.deepEqual(reviewed,['k'])
  await inspect(sample,[{...verified,state:'complete',recordState:'complete',indexState:'complete'}])
  assert.ok(!find(/续做/)&&get('batchXlsx'))
  ctx.playing=true
  await actions.batchHistory();assert.ok(liveHistory)
})().catch(e=>{console.error(e);process.exitCode=1})
"""
    subprocess.run([node, "-e", js, str(script)], check=True, timeout=15)
