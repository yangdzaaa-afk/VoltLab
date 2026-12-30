// Real inspection warning and library dialog with an isolated DOM and bridge.
'use strict'
const vm = require('node:vm'), fs = require('node:fs'), path = require('node:path')
const assert = require('node:assert/strict')
const ctx = vm.createContext({ assert, structuredClone, console, Promise })
vm.runInContext(`
class Node {
  constructor(tag, text = '') { this.tag=tag; this.textContent=text; this.children=[]; this.value=''; this.isConnected=true; this.classList={toggle:(k,v)=>this[k]=v}; this.open=false }
  append(...nodes){this.children.push(...nodes)}
  replaceChildren(...nodes){this.children=nodes}
  get options(){return this.children}
  add(o){this.append(o); if(this.children.length===1)this.value=o.value}
  close(){this.open=false}
}
const nodes = new Map()
const $ = id => {if(!nodes.has(id))nodes.set(id,new Node('div'));return nodes.get(id)}
const el = (tag,text) => new Node(tag,text)
const text = (id,value)=>$(id).textContent=value
const btn = (label,run) => Object.assign(el('button',label),{run})
const select = pairs => {const n=el('select');for(const [v,t] of pairs)n.add(Object.assign(el('option',t),{value:v}));return n}
const line = (label,input)=>{const n=el('line',label);n.append(input);return n}
const dialog = (title,children)=>{ $('box').open=true; $('body').replaceChildren(...children); text('title',title) }
const desk = {decorate(){}}
let selection=[0,1], view='curve', files=[['a','E'],['b','E']], updates=0
const document = {querySelectorAll:()=>selection.map(value=>({value}))}
const ref = () => Object.fromEntries(['kind','offset','ph','temp'].map(k=>[k,$(k).value]))
const schedule = () => updates++
const calls=[], applied=[]
let resolve, reject
const api = (name,p) => {calls.push([name,p]);return new Promise((ok,no)=>{resolve=ok;reject=no})}
$('options').elements={basis:{value:'original'}}
$('kind').append(...[['','Reference unknown'],['total','Total offset'],['ags','Ag/AgCl']].map(([value,textContent])=>({value,textContent})))
`,ctx)
for(const p of ['shell/library.js','plots/inspection.js']) vm.runInContext(fs.readFileSync(path.join(process.argv[2],'voltlab/ui/scripts',p),'utf8'),ctx)
;(async()=>await vm.runInContext(`(async()=>{
conditionScope.apply = o => applied.push(structuredClone(o))
const warnings=['存在缺失的参比条件；显示原始电位，不自动换算 RHE。','存在未记录的电极面积；显示绝对电流，不自动归一化。']
renderChecks(warnings)
assert.equal($('conditionNotes').hidden,false)
assert.equal($('conditionNotes').open,true)
assert.equal($('conditionNotes').attention,true)
const action=()=>$('conditionNotes').children.at(-1).run()
const pane=()=>$('body').children[0]
const raw=() => pane().children.at(-1).children[1].run()
const confirm=() => pane().children.at(-1).children[0].run()
action()
assert.equal($('title').textContent,'叠图 · 缺少分析条件')
const selectBasis=pane().children[1].children[0]
selectBasis.value='raw';selectBasis.onchange()
const refRows=pane().children[2].children
refRows[0].children[0].value='total';refRows[0].children[0].onchange()
refRows[1].children[0].value='0.8';pane().children[3].children[0].value='0.5'
const one=confirm();assert.equal(calls.at(-1)[0],'reviewOverlayConditions')
assert.equal(JSON.stringify(calls.at(-1)[1]),JSON.stringify({ids:[0,1],options:{basis:'raw',ref:{kind:'total',offset:'0.8',ph:'',temp:''},area:'0.5'}}))
assert.equal(applied.length,0)
reject(Error('incompatible known source'));await one
assert.equal($('feedback').textContent,'incompatible known source');assert.equal(applied.length,0);assert.equal($('box').open,true)
const two=confirm();resolve([]);await two
assert.equal(applied.length,1);assert.equal(applied[0].basis,'raw');assert.equal(updates,1);assert.equal($('box').open,false)
// Raw fallback and stale selection after the asynchronous preflight.
$('options').elements.basis.value='original';action()
const three=raw();selection=[1];resolve([]);await three
assert.equal(applied.length,1);assert.equal(updates,1)
selection=[0,1];action();const four=raw();resolve([]);await four
assert.equal(applied.length,2);assert.equal(applied[1].basis,'original');assert.equal(applied[1].area,'');assert.equal(updates,2)
$('conditionNotes').open=false;renderChecks([]);renderChecks(warnings)
assert.equal($('conditionNotes').open,false) // do not keep reopening a dismissed notice
selection=[0];renderChecks(warnings);assert.equal($('conditionNotes').children.at(-1).tag,'p')
})()`,ctx))().catch(e=>{console.error(e);process.exitCode=1})
