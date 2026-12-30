"""Exercise the actual settings/default export JS in an offline bridge double."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/shell/export_preferences.js"

HARNESS = r"""
const assert=require('node:assert/strict')
const vm=require('node:vm')
const fs=require('node:fs')
const ctx=vm.createContext({assert})
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
vm.runInContext(`
class Element {
  constructor(tag,text=''){this.tag=tag;this.textContent=text;this.children=[]}
  prepend(node){this.children.unshift(node)}
  setAttribute(){}
}
const el=(tag,text)=>new Element(tag,text)
const btn=(text,fn)=>Object.assign(el('button',text),{click:fn})
const modal={open:false,close(){this.open=false}}
const visibleButton={disabled:false}
const $=id=>id==='box'?modal:visibleButton
const dialog=(title,nodes)=>Object.assign(modal,{open:true,title,nodes})
const messages=[],calls=[]
const status=(text,error)=>messages.push({text,error})
const tools=()=>{}
const state={formats:['opju'],available:['png','svg','pdf','xlsx'],
  unavailable:{opju:'OPJU 未接入'},warning:''}
let cancellation=null, fail=null, snapshots=0
const payload=()=>({ids:[0,1],o:{n:++snapshots}})
const api=async(cmd,p)=>{
  calls.push([cmd,p])
  if(cmd==='readExportPreferences')return structuredProfile()
  if(cmd==='setExportPreferences'){state.formats=p.formats;return structuredProfile()}
  assert(state.available.includes(cmd), 'unsupported format dispatched: '+cmd)
  if(cmd===cancellation)return '已取消'
  if(cmd===fail)throw Error('模拟保存失败')
  return '已保存到 file.'+cmd
}
function structuredProfile(){return JSON.parse(JSON.stringify(state))}
const action=(text)=>modal.nodes.find(n=>n.tag==='button'&&n.textContent.includes(text))
const formats=()=>calls.filter(([cmd])=>state.available.includes(cmd))
`,ctx)
;(async()=>await vm.runInContext(`(async()=>{
  // First use: OPJU is preferred but not supported, no format is substituted.
  await preferredExport()
  assert.equal(formats().length,0)
  assert(modal.open)
  assert(modal.nodes.some(n=>n.textContent.includes('OPJU 未接入')))
  assert(!action('仅导出'))
  // Configure PNG as additional output and keep wanted future OPJU.
  await action('修改默认').click()
  const fields=modal.nodes.filter(n=>n.tag==='label')
  assert.equal(fields.length,5)
  assert(fields[0].children[0].checked)
  assert(!fields[1].children[0].checked)
  fields[1].children[0].checked=true
  await action('保存默认').click()
  assert.equal(state.formats.join(','),'opju,png')
  modal.close()
  await preferredExport()
  assert.equal(formats().length,0)
  await action('仅导出').click()
  assert.equal(formats().map(x=>x[0]).join(','),'png')
  assert.equal(state.formats.join(','),'opju,png')
  // All supported explicit defaults use a shared view snapshot.
  state.formats=['svg','pdf','xlsx']
  calls.length=0
  cancellation='pdf'
  await preferredExport()
  assert.equal(formats().map(x=>x[0]).join(','),'svg,pdf')
  assert.equal(formats()[0][1],formats()[1][1])
  assert(messages.at(-1).text.includes('已保存到 file.svg'))
  assert(messages.at(-1).text.includes('已取消'))
  calls.length=0
  cancellation=null
  fail='pdf'
  await preferredExport()
  assert.equal(formats().map(x=>x[0]).join(','),'svg,pdf')
  assert(messages.at(-1).error)
  assert(messages.at(-1).text.includes('已保存到 file.svg'))
  assert(messages.at(-1).text.includes('模拟保存失败'))
  calls.length=0
  visibleButton.disabled=true
  await preferredExport()
  assert.equal(calls.length,0)
})()`,ctx))().catch(e=>{ console.error(e);process.exitCode=1 })
"""


@pytest.mark.skipif(not NODE, reason="Node is required to execute the JS controller")
def test_default_export_ui_uses_explicit_supported_choices_only():
    subprocess.run([NODE, "-e", HARNESS, str(SCRIPT)], check=True, timeout=20)
