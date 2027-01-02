"""Execute actual experiment-form construction and presentation refresh in Node.

No browser, user files, device, or instrument bridge are used. The backend
catalog is real; the DOM double models labels, options and immutable fields.
"""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from voltlab.experiments.methods import CODES, FIELDS, GROUPS, LABELS, METHODS, OPTIONS

NODE = shutil.which("node")
UI = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts"

HARNESS = r"""
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const path = require('node:path')
const catalogData = JSON.parse(process.argv[2])
const ctx = vm.createContext({assert,catalogData})
vm.runInContext(`
class Node {
  constructor(tag, text='') {
    this.tagName=tag.toUpperCase();this.children=[];this.childNodes=[];this.dataset={}
    this.className='';this.classList={add:k=>this.className+=' '+k,toggle(){}}
    this.value='';this.title='';this.attributes={};this._id=''
    if(text!== '')this.textContent=text
  }
  set id(v){this._id=v}
  get id(){return this._id}
  get textContent(){return this.childNodes.map(n=>n.nodeType===3?n.nodeValue:n.textContent).join('')}
  set textContent(t){this.children=[];this.childNodes=[{nodeType:3,nodeValue:String(t)}]}
  get parentElement(){return this.parent}
  get firstChild(){return this.children[0]||this.childNodes[0]}
  get childElementCount(){return this.children.length}
  get options(){return this.children}
  detach(n){
    if(n.parent){
      n.parent.children=n.parent.children.filter(x=>x!==n)
      n.parent.childNodes=n.parent.childNodes.filter(x=>x!==n)
    }
    n.parent=this
  }
  append(...nodes){for(const n of nodes){this.detach(n);this.children.push(n);this.childNodes.push(n)}}
  prepend(...nodes){for(const n of nodes)this.detach(n);this.children.unshift(...nodes);this.childNodes.unshift(...nodes)}
  after(n){
    const p=this.parent;p.detach(n);p.children.splice(p.children.indexOf(this)+1,0,n)
    p.childNodes.splice(p.childNodes.indexOf(this)+1,0,n)
  }
  replaceChildren(...nodes){this.children=[];this.childNodes=[];this.append(...nodes)}
  add(n){this.append(n)}
  addEventListener(k,handler){
    this.listeners ??= {}
    ;(this.listeners[k] ??= []).push(handler)
  }
  dispatchEvent(e){for(const handler of this.listeners?.[e.type]||[])handler.call(this,e)}
  contains(n){return !!n&&(n===this||this.children.some(c=>c.contains(n)))}
  setAttribute(k,v){this.attributes[k]=v}
  matches(q){
    if(q.startsWith('.'))return this.className.split(' ').includes(q.slice(1))
    if(q==='option[value=""]')return this.tagName==='OPTION'&&this.value===''
    if(q.startsWith('label[for="'))return this.tagName==='LABEL'&&this.htmlFor===q.slice(11,-2)
    return this.tagName===q.toUpperCase()
  }
  querySelector(q){return this.querySelectorAll(q)[0]}
  querySelectorAll(q){return this.children.flatMap(n=>[...(n.matches(q)?[n]:[]),...n.querySelectorAll(q)])}
}
class Option extends Node {
  constructor(label,value){super('option',label);this.value=String(value)}
}
const root = new Node('body')
const find = (n,id)=>n.id===id?n:n.children.map(c=>find(c,id)).find(Boolean)
const add = (id,tag='div',parent=root)=>{const n=new Node(tag);n.id=id;parent.append(n);return n}
const form=add('form','form'), inputs=add('inputs','div',form), basisWrap=add('basisWrap','div',form)
add('basis','select',basisWrap)
for(const id of ['benchStart','caption','methods','name','manual','ph','temp','offset','area','kind','enqueue','total'])add(id)
const document={createElement:t=>new Node(t),getElementById:id=>find(root,id),querySelector:q=>root.querySelector(q)}
let language='zh-CN'
const uiLanguage={label:(zh,en)=>language==='en'?en:zh,methodName:(_,zh)=>zh}
const macroOrigin=null
const calls=[]
const window={pywebview:{api:{call:(...args)=>{calls.push(args);throw Error('unexpected bridge call')}}}}
const schedule=()=>{throw Error('presentation refresh must not schedule acquisition')}
`,ctx)
for(const file of ['shell/controls.js','shell/state.js','workflow/planning.js','shell/workspace.js','workflow/sequence.js'])
  vm.runInContext(fs.readFileSync(path.join(process.argv[1],file),'utf8'),ctx)
vm.runInContext(`
[groups,methods,defs,codes,choices,labelsByMethod]=catalogData
resistorChecks=[];benchLimits={}
$('area').value='0.25';$('kind').value='';$('ph').value='7';$('temp').value='25'
$('name').value='工具';$('basis').value='raw'
for (const k of ['eis','impt','impe','acv','shacv']) {
  const bias=(value)=>planChoices(choices.bias,k,'bias',value).map(x=>x[0])
  assert(!bias('off').includes('range'))
  assert(bias('range').includes('range'))
  assert.equal(bias('on').includes('below001'), k.startsWith('i')||k==='eis')
}
const highModes=(value)=>planChoices(choices.impedance,'eis','impedance',value).map(x=>x[0])
assert.equal(highModes('single').join(), 'single')
for(const value of ['ft','galv','multisine'])
  assert.equal(highModes(value).join(), 'single,'+value)
const han=/[\\u3400-\\u9fff]/
let fieldCount=0
for(const [k,[name,keys]] of Object.entries(methods)){
  language='zh-CN'
  const values=Object.fromEntries(keys.map(key=>[key,defs[key][1]]))
  if('ei' in values)values.ei='-0.625'
  if(k==='ftacv')values.total='12288'
  if(k==='be')values.beRunTime='86400'
  method(k,values,currentMethod(k)?'density':null)
  const capture=()=>keys.map(key=>{
    const n=$('field_'+key), label=document.querySelector('label[for="'+n.id+'"]')
    assert(label,key)
    return {n,label:label.textContent,value:n.value,options:Array.from(n.options||[],o=>[o.value,o.textContent])}
  })
  const original=capture()
  assert(original.some(x=>han.test(x.label)),k)
  const oldBasis=currentEntryBasis
  const oldRef=JSON.stringify(ref())
  const oldName=$('name').value
  const oldInputs=$('inputs')
  language='en'
  refreshPlanningLabels()
  const english=capture()
  english.forEach((entry,i)=>{
    const prior=original[i]
    assert.equal(entry.n,prior.n,k+' field identity')
    assert.equal(entry.value,prior.value,k+' value')
    assert.deepEqual(entry.options.map(x=>x[0]),prior.options.map(x=>x[0]),k+' option values')
    assert(!han.test(entry.label),k+' '+entry.label)
    for(const [,label] of entry.options)assert(!han.test(label),k+' '+label)
    fieldCount++
  })
  if(k==='cp')assert(document.querySelector('label[for="field_current"]').textContent.includes('Cathodic current / mA cm⁻²'))
  if(k==='be')assert.equal(document.querySelector('label[for="field_ei"]').textContent,'Electrolysis potential / V')
  if(k==='it')assert($('field_charge').title.includes('net charge reaches this magnitude'))
  if(k==='be'){
    assert($('field_beGuard').title.includes('whole number of intervals'))
    assert.equal($('field_beRunTime').value,'86400')
    assert($('inputs').querySelector('.cutoffNote').textContent.includes('run-time'))
    const auto=$('field_auto'), manual=$('field_sens')
    const before=auto.value
    for(const mode of ['on','off',before]){
      auto.value=mode
      auto.dispatchEvent({type:'change'})
      assert.equal(manual.parentElement.hidden,mode==='on')
      assert.equal($('field_beRunTime').value,'86400')
    }
  }
  if(k==='ftacv'){
    const explicit=$('field_total').options.find(o=>o.value==='12288')
    assert.equal(explicit.textContent,'12288 · Review required')
    assert.equal($('field_total').value,'12288')
  }
  assert.equal($('inputs'),oldInputs)
  assert.equal(currentEntryBasis,oldBasis)
  assert.equal(JSON.stringify(ref()),oldRef)
  assert.equal($('name').value,oldName)
  language='zh-CN'
  refreshPlanningLabels()
  const restored=capture()
  restored.forEach((entry,i)=>{
    assert.equal(entry.n,original[i].n)
    assert.equal(entry.label,original[i].label)
    assert.equal(entry.value,original[i].value)
    assert.deepEqual(entry.options,original[i].options)
  })
}
assert.equal(Object.keys(methods).length,31)
assert(fieldCount>200)
assert.equal(calls.length,0)
assert.equal($('name').value,'工具')
// Unknown labels are not guessed or mechanically translated.
language='en'
assert.equal(planCatalogLabel('新参数 / V'),'新参数 / V')
for(const [zh] of Object.values(defs))assert(!han.test(planCatalogLabel(zh)),zh)
for(const labels of Object.values(labelsByMethod))for(const zh of Object.values(labels))
  assert(!han.test(planCatalogLabel(zh)),zh)
language='zh-CN'
assert.equal(planCatalogLabel('初始电位 / V'),'初始电位 / V')
// Re-label the existing queue while editing a draft, without calling table().
const queueNode=add('queue','table')
const headerRow=Array.from({length:5},()=>new Node('th','旧标题'))
const ops=new Node('td')
const editButton=new Node('button','编辑'),waitButton=new Node('button','编辑等待'),removeButton=new Node('button','移除')
ops.append(editButton,waitButton,removeButton)
const condition=new Node('td','浓度 1 M · 人工等待：更换样品')
condition.dataset.planNote='浓度 1 M'
const sample=new Node('td','工具')
queueNode.rows=[{cells:headerRow},{cells:[sample,new Node('td','CV'),condition,new Node('td','4 s'),ops]}]
queue=[{name:'工具',tech:'cv',waitBefore:'更换样品',fields:{ei:'-0.625'}}]
edit=0
const queueBefore=JSON.stringify(queue)
language='en'
refreshPlanningLabels()
assert.equal(headerRow[0].textContent,'Name')
assert.equal(sample.textContent,'工具')
assert.equal(condition.textContent,'浓度 1 M · Manual wait: 更换样品')
assert.equal(waitButton.textContent,'Edit wait')
assert.equal($('enqueue').textContent,'Save changes')
assert.equal($('name').value,'工具')
assert.equal(edit,0)
assert.equal(JSON.stringify(queue),queueBefore)
language='zh-CN'
refreshPlanningLabels()
assert.equal(condition.textContent,'浓度 1 M · 人工等待：更换样品')
assert.equal(headerRow[0].textContent,'名称')
assert.equal($('enqueue').textContent,'保存修改')
assert.equal(edit,0)
assert.equal(JSON.stringify(queue),queueBefore)
`,ctx)
"""


@pytest.mark.skipif(not NODE, reason="Node.js required for planning UI tests")
def test_all_methods_switch_language_in_place_without_mutating_parameters():
    catalog = [GROUPS, METHODS, FIELDS, CODES, OPTIONS, LABELS]
    subprocess.run(
        [NODE, "-e", HARNESS, str(UI), json.dumps(catalog, ensure_ascii=False)],
        check=True,
        timeout=20,
    )


@pytest.mark.skipif(not NODE, reason="Node.js required for manual wait UI tests")
def test_english_manual_wait_matches_chinese_gate_semantics():
    from tests.desktop.test_trial_wait_ui import HARNESS as WAIT_HARNESS

    # Reuse the production-routing regression harness but select English via
    # the real planning label function. The waiting instruction is user data
    # and deliberately remains in Chinese.
    harness = WAIT_HARNESS.replace(
        "const ctx = vm.createContext({assert,setTimeout,clearTimeout})",
        "const ctx = vm.createContext({assert,setTimeout,clearTimeout,"
        "uiLanguage:{label:(zh,en)=>en}})\n"
        "vm.runInContext(fs.readFileSync(process.argv[2],'utf8'),ctx)",
    ).replace(
        "assert.equal(modal.title,'等待人工确认')",
        "assert.equal(modal.title,'Await manual confirmation')\n"
        "    assert.equal(modal.children[0].children[1].textContent,'准备下一项')\n"
        "    assert.equal($('trialWaitContinue').textContent,'Confirm and continue trial')\n"
        "    assert.equal($('trialWaitStop').textContent,'Stop sequence')",
    )
    assert harness != WAIT_HARNESS
    subprocess.run(
        [
            NODE,
            "-e",
            harness,
            str(UI / "workflow/trial_batch.js"),
            str(UI / "workflow/planning.js"),
        ],
        check=True,
        timeout=15,
    )
