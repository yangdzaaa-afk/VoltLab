"""Execute the real scale-switching JavaScript in a minimal offline form harness."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/workflow/planning.js"

HARNESS = r"""
const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
const ctx = vm.createContext({assert})
vm.runInContext(fs.readFileSync(process.argv[1], 'utf-8'), ctx)
vm.runInContext(`
  let refState={kind:'ags', ph:'', temp:'25'}, area='0.5', tech='cv'
  let accept=false, calls=[], errors=[], stale=false, scheduled=0
  const controls={
    basis:{value:'rhe'}, form:{inert:false},
    field_ei:{value:'0.6'}, field_si:{value:'1'},
    field_current:{value:'-5'}, field_final:{value:'5'}, currentBasis:{value:'absolute'},
  }
  const $=k=>controls[k]
  const document={querySelector:()=>null}
  const confirm=()=>accept
  const issue=e=>errors.push(e.message)
  const schedule=()=>scheduled++
  const planConditions=()=>({ref:{...refState}, area})
  const row=()=>({
    ...planConditions(), tech, basis:currentBasis, currentBasis:currentEntryBasis,
    fields:{ei:controls.field_ei.value,si:controls.field_si.value,
      current:controls.field_current.value,final:controls.field_final.value}
  })
  const api=async (cmd,p)=>{
    calls.push(cmd)
    if(cmd==='planReference') return p.ref.ph ? .8 : null
    if(cmd==='rebase'){
      if(!p.row.ref.ph) throw Error('RHE requires reference')
      if(stale) refState={...refState,ph:'2'}
      return {...p.row.fields,ei:String(Number(p.row.fields.ei)+
        (p.target==='raw'?-.8:.8))}
    }
    if(cmd==='rebaseCurrent'){
      const factor=p.target==='density'?1/Number(p.row.area):Number(p.row.area)
      return {...p.row.fields,current:String(Number(p.row.fields.current)*factor),
        final:String(Number(p.row.fields.final)*factor)}
    }
    throw Error('unexpected API call '+cmd)
  }
`,ctx);
(async ()=>{
  await vm.runInContext(`(async()=>{
    // With missing reference, cancellation must preserve the old RHE tag
    // and values; explicit opt-in is the only numeric relabelling route.
    controls.basis.value='raw'
    await changeScale()
    assert.equal(currentBasis,'rhe')
    assert.equal(controls.basis.value,'rhe')
    assert.equal(controls.field_ei.value,'0.6')
    assert.deepEqual(calls,['planReference'])
    accept=true
    controls.basis.value='raw'
    await changeScale()
    assert.equal(currentBasis,'raw')
    assert.equal(controls.field_ei.value,'0.6')
    // A missing reference cannot make a raw input masquerade as RHE.
    controls.basis.value='rhe'
    await changeScale()
    assert.equal(currentBasis,'raw')
    assert.equal(controls.basis.value,'raw')
    // Known reference actually converts; unchanged increment is not shifted.
    refState={kind:'total',offset:'0.8',ph:'7'}
    controls.basis.value='rhe'
    await changeScale()
    assert.equal(currentBasis,'rhe')
    assert.ok(Math.abs(Number(controls.field_ei.value)-1.4)<1e-12)
    assert.equal(controls.field_si.value,'1')
    // Reference edited during a pending API response cancels application.
    stale=true
    controls.basis.value='raw'
    await changeScale()
    assert.equal(currentBasis,'rhe')
    assert.equal(controls.basis.value,'rhe')
    assert.ok(Math.abs(Number(controls.field_ei.value)-1.4)<1e-12)
    assert.equal(controls.form.inert,false)
    tech='cpcr'
    controls.currentBasis.value='density'
    await changeCurrentScale()
    assert.equal(currentEntryBasis,'density')
    assert.equal(controls.field_current.value,'-10')
    assert.equal(controls.field_final.value,'10')
    controls.currentBasis.value='absolute'
    await changeCurrentScale()
    assert.equal(currentEntryBasis,'absolute')
    assert.equal(controls.field_current.value,'-5')
    assert.equal(controls.field_final.value,'5')
    // Density is not silently reinterpreted by clearing the area.
    controls.currentBasis.value='density'
    await changeCurrentScale()
    assert.equal(currentEntryBasis,'density')
    area=''
    accept=false
    controls.currentBasis.value='absolute'
    await changeCurrentScale()
    assert.equal(currentEntryBasis,'density')
    assert.equal(controls.currentBasis.value,'density')
    assert.equal(controls.field_current.value,'-10')
    accept=true
    controls.currentBasis.value='absolute'
    await changeCurrentScale()
    assert.equal(currentEntryBasis,'absolute')
    assert.equal(controls.field_current.value,'-10')
    assert.equal(controls.form.inert,false)
  })()`,ctx)
})().catch(e=>{console.error(e);process.exitCode=1})
"""


@pytest.mark.skipif(not NODE, reason="Node.js required for offline UI behavior proof")
def test_explicit_unit_switches_preserve_setpoint_tags():
    subprocess.run([NODE, "-e", HARNESS, str(SCRIPT)], check=True, timeout=15)
