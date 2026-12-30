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
nodes.options = {elements:{basis:{value:'raw'}}}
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
    selectCurve([0,1])
    assert.equal(nodes.options.elements.basis.value,'original')
    assert.equal(nodes.area.value,'')
    assert.equal(nodes.offset.value,'')
    conditionScope.apply({ref:{kind:'total',offset:'0.6',ph:'',temp:''},area:'1'})
    nodes.options.elements.basis.value='raw'
    // The manually applied condition is bound to this precise selection.
    const entries=conditionScope.save()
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
  `, context)
})().catch(err=>{console.error(err);process.exitCode=1})
