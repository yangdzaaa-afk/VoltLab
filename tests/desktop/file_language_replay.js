'use strict'

// Real controllers with an in-memory DOM and bridge; no file picker, device,
// Origin, or network is touched. Both languages exercise the same commands.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const root = process.argv[2]
const ctx = vm.createContext({ assert, structuredClone, setTimeout, clearTimeout })
vm.runInContext(`
class Element {
  constructor(tag, content='') {
    this.tag=tag; this.content=content; this.children=[]; this.dataset={};
    this.classList={add(){},remove(){},toggle(){}}; this.hidden=false; this.disabled=false;
    this.value=''; this.isConnected=true; this.scrollTop=0; this.attributes={}
  }
  get textContent(){return this.content+this.children.map(c=>c.textContent).join('')}
  set textContent(v){this.content=String(v);this.children=[]}
  append(...args){this.children.push(...args)}
  prepend(n){this.children.unshift(n)}
  setAttribute(k,v){this.attributes[k]=v}
  removeAttribute(k){delete this.attributes[k]}
  select(){}
  focus(){}
  setSelectionRange(){}
  checkValidity(){return true}
  replaceChildren(...args){this.content='';this.children=args}
  querySelectorAll(query){const all=this.children.flatMap(n=>[n,...n.querySelectorAll('*')]);return query==='*'?all:all.filter(n=>query.split(', ').includes(n.tag))}
  querySelector(query){return this.querySelectorAll(query)[0]}
}
const el=(tag,content)=>new Element(tag,content)
const btn=(text,fn)=>Object.assign(el('button',text),{click:fn})
const line=(text,node)=>Object.assign(el('label',text),{child:node})
const select=pairs=>Object.assign(el('select',''),{options:pairs.map(([value,text])=>({value,text})),pairs,value:pairs[0][0],selectedIndex:0})
const modal={open:false,close(){this.open=false}}
const controls={box:modal,preferredExport:{disabled:false},options:{elements:{currentSign:{value:'record'}}}}
const nodes=()=>modal.nodes.flatMap(n=>[n,...n.querySelectorAll('*')])
const $=id=>controls[id]||nodes().find(n=>n.id===id)
let language='zh-CN'
const uiLanguage={label:(zh,en)=>language==='zh-CN'?zh:en,methodName:(key,zh)=>language==='zh-CN'?zh:key==='lsv'?'Linear sweep voltammetry':zh,settings(){}}
const dialog=(title,nodes)=>{Object.assign(modal,{open:true,title,nodes})}
const calls=[],messages=[],confirmations=[]
const status=(text,error)=>messages.push({text,error})
let accepted=false
const confirm=text=>{confirmations.push(text);return accepted}
const payload=()=>({ids:[0,1],o:{area:'0.5',eq:'0.6'}})
let profile={formats:['opju'],available:['png'],unavailable:{opju:'Orglab 未接入'},notes:['A backend note'],warning:''}
let autoKeep=true, chiReply=null
const record={file:'科研_，第1条.vlt',first:'真实样品',sample:'真实样品',technique:'LSV',source:'instrument',state:'complete',
  points:14,expected:21,integrity:{storage:'complete',metadata:'ok',plan:'short',
    channels:[{recorded:14,planned:21}], device:{exit:'unknown',port:'closed'}},started:'2026-12-30T04:30:00',count:1}
const originals=JSON.stringify(record)
let listing=[record]
const api=async(cmd,p)=>{
  calls.push([cmd,p])
  if(cmd==='readExportPreferences')return structuredClone(profile)
  if(cmd==='setExportPreferences'){profile.formats=p.formats;return structuredClone(profile)}
  if(cmd==='recordRetention')return {autoKeep}
  if(cmd==='temporaryRecords')return {active:false,records:[{file:'研究样品.vlt'}],retained:1,nonce:'same-nonce'}
  if(cmd==='setRecordRetention'){autoKeep=p.autoKeep;return {autoKeep}}
  if(cmd==='closeDiscardTemporary')return true
  if(cmd==='recordings')return listing
  if(cmd==='chiExportPreview')return {name:'原始CV样品',points:100,method:'CV',token:'frozen-token',warning:'真实原厂验证尚待完成'}
  if(cmd==='chiExport')return chiReply
  if(cmd==='convertPick')return ['中文，原始样品.BIN']
  if(cmd==='convertPreview')return {method:'CV',channels:1,rows:11,output:11,warning:'',text:'原始数据 0.12345'}
  if(profile.available.includes(cmd))return '已保存到 用户文件.'+cmd
  throw Error('Unexpected command: '+cmd)
}
const methods={lsv:['线性扫描伏安法']},code=k=>k.toUpperCase(),playing=false
const batches={history(){}},saveWholeRecord=()=>btn('save',()=>{}),stampText=()=>'',modeName=x=>x
const text=(id,value)=>messages.push({id,text:value})
const restoreRecord=(...args)=>calls.push(['restore',args])
const timelineView=()=>{}
let files=[['旧的样品','E'],['新的样品','E',2,null,'LSV',null,{sessionReceived:'device'}]]
let selected=[0,1]
const checked=()=>selected
controls.libraryScope={value:'all',options:[{},{},{}]}
controls.filter={value:''}
controls.libraryFilterStatus={hidden:true}
controls.files={children:files.map(row=>({textContent:row[0],hidden:false}))}
const hidden=()=>controls.files.children.map(line=>line.hidden)
`,ctx)
const read = rel=>fs.readFileSync(path.join(root,'voltlab/ui/scripts',rel),'utf8')
const live = read('workflow/live.js')
vm.runInContext(live.slice(live.indexOf('function historyRef('),live.indexOf('async function restoreRecord(')),ctx)
for(const file of ['shell/library_filter.js','shell/export_preferences.js','shell/tools.js','workflow/record_browser.js','workflow/conversion.js'])vm.runInContext(read(file),ctx)
;(async()=>await vm.runInContext(`(async()=>{
  // Existing filter selection remains intact even when visible wording changes.
  libraryFilter.refresh([1]); controls.libraryScope.value='received'; libraryFilter.apply()
  assert.equal(libraryFilter.label(files[1]),'本次设备采集')
  assert.deepEqual(hidden(),[true,false]); assert.deepEqual(selected,[0,1])
  language='en-navigation-preview';libraryFilter.localize()
  assert.equal(controls.libraryScope.options[1].text,'Received this session (1)')
  assert.deepEqual(hidden(),[true,false])
  assert.deepEqual(selected,[0,1])
  assert.match(controls.libraryFilterStatus.textContent,/1 selected traces hidden/)
  // Export availability stays authoritative. Interface labels do not fake availability.
  await preferredExport();assert.match(modal.title,/Availability/)
  assert(nodes().some(n=>n.textContent.includes('Orglab 未接入')))
  assert(nodes().some(n=>n.textContent.includes('A backend note')))
  assert(!calls.some(([cmd])=>cmd==='opju'))
  await nodes().find(n=>n.tag==='button'&&n.textContent.includes('Change default')).click()
  assert.equal(modal.title,'Default export formats')
  assert(nodes().some(n=>n.textContent.includes('project events')))
  assert(nodes().some(n=>n.textContent.includes('currently unavailable')))
  profile.available=['opju']; profile.unavailable={}
  await preferredExport()
  assert.deepEqual(calls.find(([cmd])=>cmd==='opju')[1],{ids:[0,1],o:{area:'0.5',eq:'0.6'}})
  assert(messages.at(-1).text.includes('用户文件.opju'))
  // Destructive retention request still requires explicit confirmation.
  await recordRetentionSettings()
  assert.equal(modal.title,'Record and recovery settings')
  assert(nodes().some(n=>n.textContent==='研究样品.vlt'))
  const discard=nodes().find(n=>n.tag==='button'&&n.textContent.startsWith('Close window'))
  await discard.click()
  assert.match(confirmations.at(-1),/original points, marks and analysis changes/)
  assert(!calls.some(([cmd])=>cmd==='closeDiscardTemporary'))
  accepted=true;await discard.click()
  assert.deepEqual(calls.at(-1),['closeDiscardTemporary',{nonce:'same-nonce',confirmed:true}])
  // History status is shown in English but filter keys and stream status remain canonical.
  modal.close();await recordBrowser.open()
  assert.equal(modal.title,'History')
  assert.equal(recordBrowser.statusOf(record),'待核对')
  assert.equal(recordBrowser.pointCount(record),'14 / 21 点')
  assert(nodes().find(n=>n.className==='recordEvidence').textContent.includes('14 / 21 points'))
  assert(nodes().find(n=>n.className==='recordEvidence').textContent.includes('Exit command not recorded'))
  const statuses=$('recordStatus').pairs
  assert(statuses.some(([key,label])=>key==='待核对'&&label.startsWith('Review required')))
  $('recordStatus').value='待核对';$('recordStatus').onchange()
  assert(!nodes().find(n=>n.className==='historyList').children[0].hidden)
  assert(modal.nodes[0].textContent.includes('真实样品'))
  assert.equal(JSON.stringify(record),originals)
  // Conversion preserves source file title, raw text and stable option data.
  modal.close();await convertBin()
  assert.equal(modal.title,'Batch BIN conversion')
  assert.equal($('convert-source').pairs[0][1],'中文，原始样品.BIN')
  assert.equal($('convert-format').pairs[0][0],'tab')
  assert.equal($('convert-sign').pairs[0][0],'record')
  await new Promise(resolve=>setTimeout(resolve,200))
  const preview=calls.find(([cmd])=>cmd==='convertPreview')[1]
  assert.equal(preview.options.separator,'tab')
  assert.equal(preview.options.currentSign,'record')
  assert(nodes().some(n=>n.textContent.includes('原始数据 0.12345')))
  // CHI exchange requires one complete CV, preview then explicit confirmation.
  assert(!chiExchangeAvailable())
  selected=[1]; files[1][4]='CV'
  assert(chiExchangeAvailable())
  modal.close();await exportChiCvDialog()
  assert.match(modal.title,/Matching template required/)
  assert(nodes().some(n=>n.textContent.includes("EIS is restricted to the verified 60-point Imp FT template layout")))
  assert(nodes().some(n=>n.textContent.includes('原始CV样品')))
  assert.deepEqual(calls.at(-1),['chiExportPreview',{ids:[1]}])
  assert(!calls.some(([cmd])=>cmd==='chiExport'))
  const exchange=nodes().find(n=>n.tag==='button'&&n.textContent.startsWith('Confirm original'))
  await exchange.click()
  assert.deepEqual(calls.at(-1),['chiExport',{ids:[1],token:'frozen-token'}])
  assert(messages.at(-1).text.includes('cancelled'))
  chiReply='已取消';await exchange.click();assert(messages.at(-1).text.includes('cancelled'))
  selected=[0,1];await assert.rejects(exchange.click(),/Selection changed/)
  selected=[1];chiReply='已保存到 用户原始CV.txt';await exchange.click()
  assert(messages.at(-1).text.includes('用户原始CV.txt'))
  selected=[1];for (const method of ['LSV','i-t','IMP']) {files[1][4]=method;assert(chiExchangeAvailable())}
  files[1][4]='CP';assert(!chiExchangeAvailable())
  selected=[0,1];assert(!chiExchangeAvailable());files[1][4]='LSV'
  // Chinese remains the default and reversible for the same controls.
  language='zh-CN';modal.close();await recordBrowser.open()
  assert.equal(modal.title,'历史记录')
  assert.equal($('recordStatus').value,'待核对')
  assert(JSON.stringify(record)===originals)
  // The same method can mean a normal sample, a replay, or a detached check.
  for(const technique of ['OCPT','ECN']){
    for(const [captureOrigin,expected] of [['sample-usb','样品测量'],['isolated','空载检查'],
      ['sample-transport-replay','样品传输回放'],[undefined,'工作站']]){
      const source=captureOrigin==='sample-transport-replay'?'capture':'instrument'
      listing=[{...record,source,technique,captureOrigin}]
      modal.close();await recordBrowser.open()
      const line=nodes().find(n=>n.className==='record').children[1].textContent
      assert(line.includes(expected),line)
      assert.equal(line.includes('空载检查'),captureOrigin==='isolated')
    }
  }
  libraryFilter.localize()
  assert.equal(controls.libraryScope.options[1].text,'本次接收 (1)')
  assert.deepEqual(selected,[0,1])
})()`,ctx))().catch(e=>{console.error(e);process.exitCode=1})
