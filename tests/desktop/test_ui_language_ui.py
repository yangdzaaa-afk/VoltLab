"""Run the actual local dictionary against all backend methods, no WebView needed."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from voltlab.experiments.methods import CODES, GROUPS, METHODS

NODE = shutil.which("node")
SCRIPT = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/shell/localization.js"

HARNESS = r"""
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const methods = JSON.parse(process.argv[2]), groups = JSON.parse(process.argv[3])
const codes = JSON.parse(process.argv[4])
const ctx = vm.createContext({assert,methods,groups,codes})
vm.runInContext(fs.readFileSync(process.argv[1],'utf8'),ctx)
vm.runInContext(`
const text = val => ({nodeType:3,nodeValue:val})
const icon = {nodeType:1,tag:'svg'}, shortcut={nodeType:1,tag:'kbd'}
const label = (val,children=[])=>({
  childNodes:[...children,text(val)],attributes:{},title:'',hidden:false,
  setAttribute(k,v){this.attributes[k]=v},
  removeAttribute(k){delete this.attributes[k]},
  get textContent(){return this.childNodes.map(n=>n.nodeValue||'').join('')},
  set textContent(s){this.childNodes=[text(s)]},
})
const tech='lsv', view='wave', code=key=>codes[key]||key.toUpperCase()
const quick={dataset:{methodKey:'lsv'},title:'线性扫描'}
const nodes={
  wave:label('实验设计',[icon]),
  projectSave:label('项目另存为…',[shortcut]),
  more:label('工具'),
  dataHeading:label('数据与通道'),
  caption:label('LSV　线性扫描'),
  methods:{querySelectorAll(){return [quick]}},
  analysisTab:label('实验条件'),
  languagePreview:{hidden:true},
  sampleName:label('工具'), axisName:label('线性扫描'), safety:label('电极夹断开'),
  number:{value:'0.8',name:'ei'},
  box:{close(){}},
}
nodes.wave.title='实验设计  Alt+1'
nodes.more.title='工具'
const $=id=>nodes[id]
let language='zh-CN', selectedDialog=null, menuVisits=0, writes=0
const api=async(cmd,p)=>{
  if(cmd==='setUiLanguage'){language=p.language;writes++}
  else assert.equal(cmd,'readUiLanguage')
  return {language,coverage:'navigation-preview',warning:''}
}
const status=()=>{}
const select=pairs=>({pairs,setAttribute(){}})
const el=(tag,content)=>({tag,content})
const btn=(content,fn)=>({tag:'button',content,fn})
const line=(content,node)=>({tag:'line',content,node})
const dialog=(title,body)=>{selectedDialog={title,body}}
const tools=()=>menuVisits++
`,ctx)
;(async()=>await vm.runInContext(`(async()=>{
  await uiLanguage.load()
  assert.equal(nodes.wave.textContent,'实验设计')
  assert(nodes.languagePreview.hidden)
  for(const [key,[name]] of Object.entries(methods)) {
    assert.equal(uiLanguage.methodName(key,name),name)
    const query=uiLanguage.methodSearch(key,name,code(key))
    assert(query.includes(name.replace(/[\\s_-]/g,'').toLowerCase()))
  }
  await uiLanguage.settings()
  let choice=selectedDialog.body.find(n=>n.tag==='line').node
  assert.equal(choice.value,'zh-CN')
  assert.equal(choice.pairs[1][0],'en-navigation-preview')
  choice.value='en-navigation-preview'
  await selectedDialog.body.find(n=>n.content==='保存 / Save').fn()
  assert.equal(writes,1)
  assert.equal(menuVisits,1)
  assert(!nodes.languagePreview.hidden)
  assert.equal(nodes.wave.textContent,'Experiment')
  assert.equal(nodes.wave.title,'Experiment design  Alt+1')
  assert.equal(nodes.wave.childNodes[0],icon)
  assert.equal(nodes.projectSave.childNodes[0],shortcut)
  assert.equal(nodes.more.title,'Tools')
  assert.equal(nodes.caption.textContent,'LSV　Linear sweep voltammetry')
  assert.equal(quick.title,'Linear sweep voltammetry')
  assert.equal(nodes.analysisTab.textContent,'Conditions')
  for(const [key,[name]] of Object.entries(methods)) {
    const en=uiLanguage.methodName(key,name)
    assert(en!==name&&!/[\\u3400-\\u9fff]/.test(en),key)
    assert(uiLanguage.methodSearch(key,name,code(key)).includes(en.replace(/[\\s_-]/g,'').toLowerCase()),key)
  }
  for(const group of Object.keys(groups))assert.notEqual(uiLanguage.groupName(group),group)
  assert.equal(nodes.sampleName.textContent,'工具')
  assert.equal(nodes.axisName.textContent,'线性扫描')
  assert.equal(nodes.safety.textContent,'电极夹断开')
  assert.equal(nodes.number.value,'0.8')
  await uiLanguage.settings()
  choice=selectedDialog.body.find(n=>n.tag==='line').node
  choice.value='zh-CN'
  await selectedDialog.body.find(n=>n.content==='保存 / Save').fn()
  assert.equal(nodes.wave.textContent,'实验设计')
  assert.equal(nodes.wave.title,'实验设计  Alt+1')
  assert.equal(nodes.more.title,'工具')
  assert.equal(nodes.caption.textContent,'LSV　线性扫描')
  assert.equal(quick.title,'线性扫描')
  assert(nodes.languagePreview.hidden)
  assert.equal(writes,2)
  assert.equal(nodes.number.value,'0.8')
})()`,ctx))().catch(e=>{console.error(e);process.exitCode=1})
"""


@pytest.mark.skipif(not NODE, reason="Node is required to run the UI language dictionary")
def test_navigation_preview_is_reversible_and_method_codes_unchanged():
    subprocess.run(
        [
            NODE,
            "-e",
            HARNESS,
            str(SCRIPT),
            json.dumps(METHODS, ensure_ascii=False),
            json.dumps(GROUPS, ensure_ascii=False),
            json.dumps(CODES, ensure_ascii=False),
        ],
        check=True,
        timeout=20,
    )


CATALOG = SCRIPT.with_name("workspace.js")
CATALOG_HARNESS = r"""
const assert=require('node:assert/strict'), fs=require('node:fs'), vm=require('node:vm')
const methods=JSON.parse(process.argv[3]), groups=JSON.parse(process.argv[4]), codes=JSON.parse(process.argv[5])
const ctx=vm.createContext({assert,methods,groups,codes})
for(const path of process.argv.slice(1,3))vm.runInContext(fs.readFileSync(path,'utf8'),ctx)
vm.runInContext(`
  class Element {
    constructor(tag,text){this.tag=tag;this.textContent=text;this.children=[];this.hidden=false;
      this.dataset={};this.value='';this.classList={toggle(){}}}
    append(...nodes){this.children.push(...nodes)}
    querySelectorAll(query){
      const all=this.children.flatMap(n=>[n,...n.querySelectorAll('*')])
      if(query==='*')return all
      return all.filter(n=>n.tag==='button')
    }
    querySelector(query){return this.querySelectorAll('button').find(n=>!n.hidden)}
    focus(){}
  }
  const el=(tag,text)=>new Element(tag,text)
  const btn=(text,fn)=>Object.assign(el('button',text),{click:fn})
  const tech='cv', code=key=>codes[key]||key.toUpperCase()
  const $=id=>id==='box'?{close(){}}:null
  let language='zh-CN', modal, chosen
  const api=async()=>({language,coverage:'navigation-preview',warning:''})
  const status=()=>{}
  const dialog=(title,nodes)=>{modal={title,nodes}}
  const pick=key=>{chosen=key}
  function lookup(term,expected){
    const [input, library, empty]=modal.nodes
    input.value=term
    input.oninput()
    const visible=library.querySelectorAll('button').filter(n=>!n.hidden)
    assert(!empty.hidden===!visible.length)
    assert.equal(visible.length,1)
    assert.equal(visible[0].children[0].textContent,code(expected))
    input.onkeydown({key:'Enter',isComposing:false,preventDefault(){}})
    assert.equal(chosen,expected)
  }
`,ctx)
;(async()=>await vm.runInContext(`(async()=>{
  await uiLanguage.load()
  desk.catalog()
  assert.equal(modal.title,'实验方法')
  assert.equal(modal.nodes[1].querySelectorAll('button').length,Object.keys(methods).length)
  lookup('square wave','swv')
  lookup('方波','swv')
  language='en-navigation-preview'
  await uiLanguage.load()
  desk.catalog()
  assert.equal(modal.title,'Experimental methods')
  lookup('开路电位','ocp')
  lookup('OCPT','ocp')
  lookup('open circuit potential','ocp')
  assert.equal(modal.nodes[1].querySelectorAll('button').find(b=>b.children[0].textContent==='OCPT').children[1].textContent,
    'Open circuit potential')
})()`,ctx))().catch(e=>{console.error(e);process.exitCode=1})
"""


@pytest.mark.skipif(not NODE, reason="Node is required to replay the real method catalog JavaScript")
def test_catalog_searches_chinese_english_and_original_code_in_both_modes():
    subprocess.run(
        [
            NODE,
            "-e",
            CATALOG_HARNESS,
            str(SCRIPT),
            str(CATALOG),
            json.dumps(METHODS, ensure_ascii=False),
            json.dumps(GROUPS, ensure_ascii=False),
            json.dumps(CODES, ensure_ascii=False),
        ],
        check=True,
        timeout=20,
    )
