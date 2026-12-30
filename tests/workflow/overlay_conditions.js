// Run the real conditionScope code with a minimal DOM/bridge, including delayed
// metadata responses. No physical instrument, user files or WebView required.
'use strict'
const vm = require('node:vm')
const fs = require('node:fs')
const assert = require('node:assert/strict')
const path = require('node:path')
const root = process.argv[2]
const code = fs.readFileSync(path.join(root, 'voltlab/ui/scripts/shell/library.js'), 'utf8')
const context = vm.createContext({ assert, structuredClone, console, Promise, setImmediate })
vm.runInContext(`
const nodes = Object.fromEntries(Object.entries({
  kind:'ag3', offset:'', ph:'14', temp:'25', area:'0.196',
}).map(([key, value]) => [key,{value}]))
const options = []
nodes.options = {elements:{...Object.fromEntries(['low','high','eq','target','cs','rates'].map(k=>[k,{value:''}])),basis:{
  value:'raw',
  add:o=>options.push(o),
  querySelector:()=>options.find(o=>o.value==='recorded'),
  addEventListener(name,fn){this.listener=fn},
}}}
const unknown={value:'',textContent:''}
nodes.kind.insertBefore=()=>{}
nodes.kind.querySelector=()=>unknown
nodes.area.parentElement={insertAdjacentElement:(_,node)=>nodes[node.id]=node}
nodes.strip={listeners:{},addEventListener(name,fn){this.listeners[name]=fn}}
function Option(textContent,value){this.textContent=textContent;this.value=value}
const btn=(label,fn)=>({textContent:label,fn,setAttribute(name,value){this[name]=value}})
const $ = (id) => nodes[id]
const ref = () => Object.fromEntries(['kind','offset','temp','ph'].map(k=>[k,nodes[k].value]))
const reflayout = () => {}
let view='wave', playing=false, selection=[], files=[['a','E'],['b','E'],['c','E']]
const document={querySelectorAll:()=>selection.map(value=>({value}))}
let updates=0
const schedule=()=>updates++
const requests=[]
const api=(cmd,p)=>new Promise(resolve=>requests.push({cmd,p,resolve}))
`, context)
vm.runInContext(code, context)
vm.runInContext(`
const selectCurve = ids => { selection=ids;conditionScope.select(ids) }
const planBefore = conditionScope.plan()
conditionScope.attach()
conditionScope.switch('curve');view='curve';selectCurve([0])
assert.equal(nodes.options.elements.basis.value,'original')
assert.equal(nodes.area.value,'')
assert.equal(nodes.ph.value,'')
assert.equal(conditionScope.plan().area,'0.196')
assert.equal(conditionScope.plan().ref.ph,'14')
selectCurve([1])
assert.equal(nodes.options.elements.basis.value,'original')
requests[0].resolve({plot:{settings:{basis:'raw',ref:{kind:'total',offset:'0.8'},area:'2'}}})
`, context)
;(async () => {
  await new Promise(resolve=>setImmediate(resolve))
  vm.runInContext(`
    assert.equal(nodes.options.elements.basis.value,'original')
    assert.equal(nodes.area.value,'')
    requests[1].resolve({plot:{settings:{basis:'raw',ref:{kind:'total',offset:'0.7'},area:'0.5'}}})
  `, context)
  await new Promise(resolve=>setImmediate(resolve))
  vm.runInContext(`
    assert.equal(nodes.options.elements.basis.value,'raw')
    assert.equal(nodes.offset.value,'0.7')
    assert.equal(nodes.area.value,'0.5')
    assert.equal(conditionScope.mode(),'recorded')
    // Same numerical fit fields can remain valid-looking after a basis shift;
    // only an effective potential scale edit invalidates them.
    const form=nodes.options.elements
    const fit=()=>({low:form.low.value,high:form.high.value,eq:form.eq.value,target:form.target.value})
    const enter=()=>Object.entries({low:'-0.1',high:'0.2',eq:'0',target:'0.04',cs:'40',rates:'10,20,40'}).forEach(([k,value])=>form[k].value=value)
    const expected={low:'-0.1',high:'0.2',eq:'0',target:'0.04'}
    const cleared={low:'',high:'',eq:'',target:''}
    enter();nodes.area.value='0.6';nodes.strip.listeners.input({target:nodes.area})
    assert.deepEqual(fit(),expected)
    nodes.offset.value='0.70';nodes.strip.listeners.input({target:nodes.offset})
    assert.deepEqual(fit(),expected)
    nodes.ph.value='12';nodes.strip.listeners.input({target:nodes.ph}) // total offset ignores pH
    assert.deepEqual(fit(),expected)
    nodes.offset.value='0.8';nodes.strip.listeners.input({target:nodes.offset})
    assert.deepEqual(fit(),cleared)
    assert.equal(form.target.placeholder,'电位标度已改变，请重新填写')
    assert.equal(form.cs.value,'40');assert.equal(form.rates.value,'10,20,40')
    enter();form.basis.value='original';form.basis.listener({target:form.basis})
    assert.deepEqual(fit(),cleared)
    enter();nodes.offset.value='0.9';nodes.strip.listeners.input({target:nodes.offset})
    assert.deepEqual(fit(),expected) // original view does not use ref parameters
    form.basis.value='raw';form.basis.listener({target:form.basis})
    assert.deepEqual(fit(),cleared)
    enter();conditionScope.apply({ref:{kind:'total',offset:'0.6'},area:'1'})
    assert.deepEqual(fit(),cleared)
    // Restore already-saved analysis values without reinterpreting on load.
    enter();conditionScope.restored([1],{basis:'raw',ref:{kind:'total',offset:'0.6'},area:'1'})
    selectCurve([1]);assert.deepEqual(fit(),expected)
    selectCurve([0,1])
    assert.equal(nodes.options.elements.basis.value,'original')
    assert.equal(nodes.area.value,'')
    assert.equal(nodes.offset.value,'')
    conditionScope.apply({ref:{kind:'total',offset:'0.6',ph:'',temp:''},area:'1'})
    nodes.options.elements.basis.value='raw'
    // The manually applied condition is bound to this precise selection.
    const entries=conditionScope.save().filter(([key])=>key==='0,1')
    assert.equal(entries[0][0],'0,1')
    assert.equal(entries[0][1].area,'1')
    requests[2].resolve({plot:{settings:{basis:'original',area:''}}})
  `, context)
  await new Promise(resolve=>setImmediate(resolve))
  vm.runInContext(`
    assert.equal(nodes.area.value,'1')
    assert.equal(nodes.offset.value,'0.6')
    selectCurve([2])
    assert.equal(nodes.area.value,'')
    selectCurve([0,1])
    assert.equal(nodes.area.value,'1')
    assert.equal(nodes.offset.value,'0.6')
    conditionScope.switch('wave');view='wave'
    assert.equal(nodes.kind.value,'ag3')
    assert.equal(nodes.ph.value,'14')
    assert.equal(nodes.area.value,'0.196')
    conditionScope.switch('curve');view='curve';selectCurve([0,1])
    assert.equal(nodes.area.value,'1')
    const saved=conditionScope.save()
    conditionScope.reset()
    conditionScope.restore(saved)
    selectCurve([0,1])
    assert.equal(nodes.area.value,'1')
    conditionScope.restored([2],{basis:'raw',area:'',ref:null})
    selectCurve([2])
    assert.equal(nodes.options.elements.basis.value,'original')
    assert.equal(nodes.kind.value,'')
    assert.equal(nodes.area.value,'')
    selectCurve([1,2])
    requests.at(-1).resolve({plot:{settings:{basis:'recorded',area:'recorded'}}})
  `, context)
  await new Promise(resolve=>setImmediate(resolve))
  vm.runInContext(`
    assert.equal(nodes.options.elements.basis.value,'recorded')
    assert.equal(nodes.kind.disabled,true)
    assert.equal(nodes.area.value,'') // Never place a text sentinel in the shared experimental input.
    assert.equal(conditionScope.area(),'recorded')
    assert.equal(nodes.recordedArea.hidden,false)
    assert.equal(nodes.recordedArea['aria-pressed'],'true')
    nodes.recordedArea.fn()
    assert.equal(conditionScope.area(),'')
    assert.equal(nodes.options.elements.basis.value,'recorded')
    nodes.recordedArea.fn()
    assert.equal(conditionScope.area(),'recorded')
    nodes.area.value='0.75'
    nodes.strip.listeners.input({target:nodes.area})
    assert.equal(conditionScope.area(),'0.75')
    conditionScope.switch('wave');view='wave'
    assert.equal(conditionScope.plan().area,'0.196')
    assert.equal(nodes.kind.disabled,false)
    assert.equal(nodes.recordedArea.hidden,true)
    conditionScope.switch('curve');view='curve';selectCurve([1,2])
    assert.equal(conditionScope.area(),'0.75')
    assert.equal(nodes.recordedArea.hidden,false)
    assert.equal(nodes.options.elements.basis.value,'recorded')
  `,context)
})().catch(err=>{console.error(err);process.exitCode=1})
