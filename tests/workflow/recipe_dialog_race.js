// Invoke the production "应用到曲线" button handler under a minimal DOM.
// Delayed checkRecipe followed by an automatic monitor selection change
// used to commit A's step to B and close the newer dialog.
'use strict'
const vm = require('node:vm')
const fs = require('node:fs')
const path = require('node:path')
const assert = require('node:assert/strict')
const context=vm.createContext({assert,structuredClone,console,Promise})
const code=fs.readFileSync(path.join(process.argv[2],'voltlab/ui/scripts/workflow/editor.js'),'utf8')
vm.runInContext(`
const nodes=new Map(), buttons=[]
function el(tag,t){
 const n={
  tag,textContent:t,children:[],isConnected:false,disabled:false,hidden:false,inert:false,
  classList:{toggle(){}},
  append(...xs){this.children.push(...xs);xs.forEach(x=>x.parentElement=this)},
  replaceChildren(...xs){this.children=[];this.append(...xs)},
  querySelectorAll(){return this.children.flatMap(x=>[...(x.name?[x]:[]),...x.querySelectorAll()])},
  querySelector(selector){return this.querySelectorAll().find(x=>selector.includes(x.name))},
  get firstChild(){return this.children[0]}
 }
 return n
}
const $=id=>{
 if(!nodes.has(id))nodes.set(id,{...el('div',''),open:true,close(){this.open=false}})
 return nodes.get(id)
}
$('options').elements={basis:{value:'original'}}
const text=(id,t)=>$(id).textContent=t
const btn=(t,fn)=>{const n=el('button',t);n.fn=fn;buttons.push(n);return n}
const select=pairs=>({...el('select',''),value:pairs[0]?.[0]??''})
const line=(label,field)=>{const n=el('div','');n.append(el('label',label),field);return n}
const dialog=(title,body)=>{body.forEach(x=>x.isConnected=true);$('box').open=true}
const baselineBench=()=>({stamp(){},update(){}})
const pointBench=()=>({stamp(){},update(){}})
const files=[['A','E'],['B','E']]
const view='curve'
const activeKind='E'
let selection=[0]
const checked=()=>selection
const schedule=()=>{}
const calls=[]
const api=(cmd,req)=>new Promise(resolve=>calls.push({cmd,req,resolve}))
const payload=()=>({ids:[...selection],o:{basis:'original',area:'',limit:100,paper:{unit:'A'}}})
`,context)
vm.runInContext(code,context)
;(async()=>{
 await vm.runInContext(`(async()=>{
   syncRecipe([0])
   signalEditor('smooth')
   const apply=buttons.find(x=>x.textContent==='应用到曲线')
   const pending=apply.fn()
   assert.equal(calls[0].cmd,'checkRecipe')
   assert.equal(calls[0].req.ids[0],0)
   selection=[1]
   syncRecipe(selection)
   calls[0].resolve(1)
   await pending
   assert.equal(recipe.steps.length,0,'A 的尚未确认处理不可写入 B')
   assert.equal($('box').open,true,'迟到操作不可关闭当前编辑框')
   assert.equal(recipes.get('0').steps.length,0,'切选后未应用的 A 草稿也保持不变')
 })()`,context)
})().catch(err=>{console.error(err);process.exitCode=1})
