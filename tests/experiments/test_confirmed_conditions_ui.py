"""Execute the actual preference UI wiring without a native window or device."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
UI = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts"
PLANNING = UI / "workflow/planning.js"
LIBRARY = UI / "shell/library.js"

COMMON = r"""
const assert=require('node:assert/strict'), vm=require('node:vm'), fs=require('node:fs')
const ctx=vm.createContext({assert,structuredClone})
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
vm.runInContext(`
  let view='wave',playing=false
  const controls={
    kind:{value:'ags',querySelector:()=>true,append(){}},offset:{value:''},
    ph:{value:'7.00'},temp:{value:'25'},area:{value:''},
    basis:{value:'rhe'}, confirmedPlanStatus:{textContent:'',title:''},
    options:{elements:{basis:{value:'raw'}}}
  }
  const $=id=>controls[id]
  const ref=()=>Object.fromEntries(['kind','offset','ph','temp'].map(k=>[k,$(k).value]))
  const reflayout=()=>{}
  const status=()=>{}
  const calls=[]
  let stored=null
  const api=async(cmd,data)=>{
    calls.push([cmd,data])
    if(cmd==='readPlanConditions') return stored?structuredClone(stored):null
    if(cmd==='confirmPlanConditions'){
      stored={...structuredClone(data),confirmedAt:'2026-12-30T12:00:00'}
      return structuredClone(stored)
    }
    if(cmd==='metadata')return {plot:{settings:{basis:'original',area:''}}}
    throw Error(cmd)
  }
  const count=cmd=>calls.filter(c=>c[0]===cmd).length
  const schedule=()=>{}
  const checked=()=>[0]
  const files=[['old trace','E']]
  const internalSelection=()=>false
  const we1Selection=()=>false
`,ctx)
"""

BASIC = r"""
vm.runInContext(`
  const planConditions=()=>({ref:ref(),area:controls.area.value})
  function applySettings(r){for(const k of ['kind','offset','ph','temp'])controls[k].value=r.ref[k]??''
    controls.area.value=r.area??''}
`,ctx)
;(async()=>{
  await vm.runInContext(`(async()=>{
    await prepareConfirmedPlan()
    assert.equal(currentBasis,'raw')
    assert.equal(controls.kind.value,'')
    assert.equal(controls.ph.value,'')
    assert.equal(controls.temp.value,'')
    assert.equal(controls.area.value,'')
    assert.equal(count('confirmPlanConditions'),0)
    assert(controls.confirmedPlanStatus.textContent.includes('尚未记住'))
    // User explicitly supplies conditions and chooses RHE.
    applySettings({ref:{kind:'ag3',offset:'',ph:'6.25',temp:'24.5'},area:'0.37'})
    setBasis('rhe')
    await rememberCurrentPlanConditions()
    assert.equal(count('confirmPlanConditions'),1)
    assert.deepEqual(Object.keys(stored).sort(),['area','basis','confirmedAt','ref'])
    assert.equal(stored.ref.ph,'6.25')
    assert(controls.confirmedPlanStatus.textContent.includes('已记住'))
    controls.ph.value='12'
    syncConfirmedPlanConditions()
    assert(controls.confirmedPlanStatus.textContent.includes('尚未记住'))
    assert.equal(stored.ref.ph,'6.25')
    // A fresh window initializes only the last confirmed context.
    await prepareConfirmedPlan()
    assert.equal(controls.ph.value,'6.25')
    assert.equal(controls.area.value,'0.37')
    assert.equal(currentBasis,'rhe')
    assert.equal(count('confirmPlanConditions'),1)
    // Loading a project is application of its own values, not confirmation.
    applySettings({ref:{kind:'total',offset:'0.12'},area:'1.25'},'wave')
    setBasis('raw')
    assert.equal(controls.offset.value,'0.12')
    assert.equal(count('confirmPlanConditions'),1)
    view='curve'
    let rejected=false
    try{await rememberCurrentPlanConditions()}catch(e){rejected=true}
    assert(rejected)
    assert.equal(stored.ref.ph,'6.25')
  })()`,ctx)
})().catch(e=>{console.error(e);process.exitCode=1})
"""

INTEGRATED = r"""
const src=fs.readFileSync(process.argv[2],'utf8')
const begin=src.indexOf('const conditionScope =')
const end=src.indexOf('function conditions()',begin)
assert(begin>=0&&end>begin)
vm.runInContext(src.slice(begin,end),ctx)
vm.runInContext(`
  const planConditions=()=>conditionScope.plan()
`,ctx)
;(async()=>{
  await vm.runInContext(`(async()=>{
    stored={basis:'rhe',ref:{kind:'ag3',offset:'',ph:'6.25',temp:'24.5'},
      area:'0.37',confirmedAt:'2026-12-30T12:00:00'}
    await prepareConfirmedPlan()
    assert.equal(controls.ph.value,'6.25')
    assert.equal(currentBasis,'rhe')
    // Historical data without recorded conditions never receives this value.
    conditionScope.switch('curve');view='curve'
    conditionScope.select([0])
    await Promise.resolve();await Promise.resolve()
    assert.equal(controls.kind.value,'')
    assert.equal(controls.ph.value,'')
    assert.equal(controls.area.value,'')
    assert.equal(controls.options.elements.basis.value,'original')
    assert.equal(planConditions().ref.ph,'6.25')
    // Explicit *analysis* conditions stay within selected data, not global.
    applySettings({ref:{kind:'sce',ph:'12',temp:'40'},area:'2.5'})
    assert.equal(controls.ph.value,'12')
    assert.equal(planConditions().ref.ph,'6.25')
    assert.equal(count('confirmPlanConditions'),0)
    conditionScope.switch('wave');view='wave'
    assert.equal(controls.ph.value,'6.25')
    assert.equal(controls.area.value,'0.37')
    assert.equal(stored.ref.ph,'6.25')
    // Old saved project's exact plan overrides initial convenience context.
    applySettings({ref:{kind:'total',offset:'0.12'},area:'1.25'},'wave')
    setBasis('raw')
    assert.equal(planConditions().ref.offset,'0.12')
    assert.equal(count('confirmPlanConditions'),0)
    assert.equal(stored.area,'0.37')
  })()`,ctx)
})().catch(e=>{console.error(e);process.exitCode=1})
"""


@pytest.mark.skipif(not NODE, reason="Node.js required for offline UI behavior proof")
def test_new_measurement_draft_explicitly_confirms_conditions():
    subprocess.run([NODE, "-e", COMMON + BASIC, str(PLANNING)], check=True, timeout=15)


@pytest.mark.skipif(not NODE, reason="Node.js required for offline UI behavior proof")
def test_integrated_condition_scope_keeps_analysis_and_project_values_independent():
    if "const conditionScope =" not in LIBRARY.read_text(encoding="utf-8"):
        pytest.skip("requires merged condition-scope implementation")
    subprocess.run([NODE, "-e", COMMON + INTEGRATED, str(PLANNING), str(LIBRARY)], check=True, timeout=15)
