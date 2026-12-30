"""Execute actual export preference controller with gated related-view option."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/shell/export_preferences.js"

JS = r"""
const assert = require('node:assert/strict')
const vm = require('node:vm'), fs = require('node:fs')
const ctx = vm.createContext({assert})
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx)
vm.runInContext(`
class Element {
  constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[]}
  prepend(node){this.children.unshift(node)}
  setAttribute(){}
}
const el=(tag,text)=>new Element(tag,text)
const btn=(text,fn)=>Object.assign(el('button',text),{click:fn})
const modal={open:false,close(){this.open=false}}
const button={disabled:false}
const mode={value:'tafel'}
const $=id=>id==='box'?modal:id==='mode'?mode:button
const dialog=(title,nodes)=>Object.assign(modal,{open:true,title,nodes})
const messages=[], calls=[]
const status=(text,error)=>messages.push({text,error})
const tools=()=>{}
let selection=1
const payload=()=>({ids:[selection],o:{mode:mode.value}})
const profile={formats:['opju','png'],available:['opju','png'],unavailable:{},warning:'',
  relatedOpju:{available:false, reason:'待模板验收', modes:['tafel','cap']}}
let failRelated=false
const api=async(cmd,p)=>{
  if(cmd==='readExportPreferences')return JSON.parse(JSON.stringify(profile))
  calls.push([cmd,p])
  if(cmd==='exportRelatedOpju'&&failRelated)throw Error(opjuPreflightPrefix+'候选拒绝')
  return '已保存'
}
const action=text=>modal.nodes.find(n=>n.tag==='button'&&n.textContent.includes(text))
`,ctx)
;(async()=>await vm.runInContext(`(async()=>{
  // Disabled gate leaves the current-figure default workflow unchanged.
  await preferredExport()
  assert.deepEqual(calls.map(x=>x[0]),['opju','png'])
  assert(!modal.open)
  calls.length=0
  // Enabled explicit choice, no output until user decides.
  profile.relatedOpju.available=true
  await preferredExport()
  assert(modal.open && calls.length===0)
  await action('仅当前图').click()
  assert.deepEqual(calls.map(x=>x[0]),['opju','png'])
  calls.length=0
  await preferredExport()
  await action('包含关联原图').click()
  assert.deepEqual(calls.map(x=>x[0]),['exportRelatedOpju','png'])
  assert.equal(calls[0][1],calls[1][1])
  calls.length=0
  // Changed selection while scope dialog is open cannot silently export it.
  await preferredExport()
  selection=2
  await action('包含关联原图').click()
  assert.equal(calls.length,0)
  assert(messages.at(-1).error)
  // A preflight refusal does not auto-fall back to ordinary OPJU.
  await preferredExport()
  failRelated=true
  await action('包含关联原图').click()
  assert.deepEqual(calls.map(x=>x[0]),['exportRelatedOpju'])
  assert(modal.open)
  await action('仅导出当前图 OPJU').click()
  assert.deepEqual(calls.map(x=>x[0]),['exportRelatedOpju','opju','png'])
  // Unsupported mode keeps single-view default, despite backend capability.
  calls.length=0
  mode.value='raw'
  await preferredExport()
  assert.deepEqual(calls.map(x=>x[0]),['opju','png'])
})()`,ctx))().catch(e=>{console.error(e);process.exitCode=1})
"""


@pytest.mark.skipif(not NODE, reason="Node needed to run actual JS")
def test_gated_related_native_choice_preserves_current_default_and_never_silently_falls_back():
    subprocess.run([NODE, "-e", JS, str(SCRIPT)], check=True, timeout=15)
