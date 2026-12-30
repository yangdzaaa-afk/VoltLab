// Exercise the actual JS recipe state and async validation helpers without
// opening a device or WebView. Delayed replies model a directory monitor,
// selection changes or a closed/reopened data-editor dialog.
'use strict'
const vm = require('node:vm')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const root = process.argv[2]
const code = fs.readFileSync(path.join(root, 'voltlab/ui/scripts/workflow/editor.js'), 'utf8')
const context = vm.createContext({ assert, structuredClone, console, Promise })
vm.runInContext(`
const nodes = new Map()
const $=id=>{
  if(!nodes.has(id)) nodes.set(id,{hidden:false,disabled:false,open:true,textContent:'',classList:{toggle(){}}})
  return nodes.get(id)
}
const text=(id,t)=>$(id).textContent=t
const files=[['old','E'],['new','E']]
const view='curve'
let selection=[0], updates=0, area='0.5'
const checked=()=>selection
const schedule=()=>updates++
const calls=[]
const api=(cmd,req)=>new Promise((resolve,reject)=>calls.push({cmd,req,resolve,reject}))
const payload=()=>({ids:[...selection],o:{basis:'original',area,limit:100,paper:{unit:'mA'}}})
const panel=()=>({isConnected:true,inert:false})
const choose=ids=>{selection=ids;syncRecipe(ids)}
const values=()=>JSON.stringify(recipe.steps)
const step=(op,value)=>({op,value:String(value)})
`, context)
vm.runInContext(code, context)
;(async () => {
  await vm.runInContext(`(async()=>{
    choose([0])
    commitRecipe([step('multiply',2)])
    const prior=values()
    // A delayed Apply on A must not mutate B, even when B has an existing draft.
    const a=panel(), aContext=recipeContext(a)
    const pending=validateRecipeChange(aContext,[step('multiply',2),step('offset',0.01)])
    assert.equal(a.inert,true)
    choose([1]); commitRecipe([step('offset',3)])
    const bBefore=values()
    calls.at(-1).resolve(1)
    assert.equal(await pending,false)
    assert.equal(values(),bBefore)
    assert.equal(a.inert,false)
    choose([0]);assert.equal(values(),prior)
    // ABA: return to the same selected curve after a selection change.
    const old=panel()
    const again=validateRecipeChange(recipeContext(old),[step('multiply',4)])
    choose([1]);choose([0]);calls.at(-1).resolve(1)
    assert.equal(await again,false);assert.equal(values(),prior)
    // Closed dialog while another has opened: the old rejection is swallowed,
    // and the stale request must not change the new dialog/recipe.
    const closed=panel()
    const rejected=validateRecipeChange(recipeContext(closed),[step('multiply',5)])
    closed.isConnected=false
    const newer=panel()
    calls.at(-1).reject(Error('late stale failure'))
    assert.equal(await rejected,false)
    assert.equal(newer.isConnected,true)
    assert.equal(values(),prior)
    // Same selection but analysis conditions changed during reference metadata read.
    const c=panel()
    const switched=validateRecipeChange(recipeContext(c),[step('multiply',6)])
    area='0.7';calls.at(-1).resolve(1)
    assert.equal(await switched,false);assert.equal(values(),prior)
    // Invalid reordered/edited step leaves the current draft intact.
    const invalid=validateRecipeChange(recipeContext(panel()),[step('multiply',0)])
    calls.at(-1).reject(Error('invalid order'))
    await assert.rejects(invalid,/invalid order/)
    assert.equal(values(),prior)
    // Exact captured request, not a later mutation of copied steps.
    const copied=[step('offset',0.2),step('multiply',2)]
    const good=validateRecipeChange(recipeContext(panel()),copied)
    copied[0].value='99'
    calls.at(-1).resolve(1)
    assert.equal(await good,true)
    const latest=values()
    assert.equal(recipe.steps[0].value,'0.2')
    // Actual one-click reset is distinct from temporary original comparison.
    resetRecipe();assert.equal(values(),'[]')
    assert.equal(activeSteps().length,0)
    undoRecipe();assert.equal(values(),latest)
    undoRecipe(true);assert.equal(values(),'[]')
    undoRecipe();undoRecipe();assert.equal(values(),prior)
    undoRecipe(true);assert.equal(values(),latest)
    choose([1]);assert.equal(values(),bBefore)
    choose([0]);assert.equal(values(),latest)
    // Static validation/UI undo/redo never asks the backend to save a record.
    assert(calls.every(c=>c.cmd==='checkRecipe'))
    assert(updates>0)
  })()`, context)
})().catch(err=>{console.error(err);process.exitCode=1})
