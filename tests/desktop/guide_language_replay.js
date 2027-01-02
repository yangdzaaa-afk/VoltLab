'use strict'

// Replay actual guide.js with the real bridge's JSON, not an invented catalog.
// No live device, browser process, file picker, or settings file is touched.
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const root = process.argv[2]
const fixture = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'))
const ctx = vm.createContext({assert, fixture, setTimeout, clearTimeout, structuredClone})
vm.runInContext(`
class Element {
  constructor(tag, content='') {
    this.tag=tag; this.content=content; this.children=[]; this.dataset={}; this.attributes={}
    this.hidden=false; this.open=false; this.value=''; this.isConnected=true; this.scrollTop=0
    const members=new Set()
    this.classList={add:x=>members.add(x),remove:x=>members.delete(x),contains:x=>members.has(x),
      toggle:(x,on)=>on?members.add(x):members.delete(x)}
  }
  append(...args){this.children.push(...args)}
  replaceChildren(...args){
    for(const child of this.children) if(typeof child==='object') child.isConnected=false
    this.content='';this.children=args
  }
  get textContent(){return this.content+this.children.map(c=>typeof c==='object'?c.textContent:c).join('')}
  set textContent(v){this.replaceChildren();this.content=String(v)}
  setAttribute(k,v){this.attributes[k]=v}
  querySelectorAll(q){
    return this.children.flatMap(n=>typeof n==='object'?[n,...n.querySelectorAll('*')]:[]).filter(n=>
      q==='*' || (q.startsWith('.')?n.classList.contains(q.slice(1)):n.tag===q))
  }
  querySelector(q){return this.querySelectorAll(q)[0]}
  focus(){document.activeElement=this}
  scrollIntoView(){}
  showModal(){this.open=true}
  close(){this.open=false;this.handlers?.close?.()}
  addEventListener(k,fn){(this.handlers??={})[k]=fn}
}
const el=(tag,content)=>new Element(tag,content)
const btn=(content,fn)=>Object.assign(new Element('button',content),{click:fn})
const controls={}
for(const id of ['projectMenu','project','box','title','cvBox','eisBox','quantBox','styleForm',
  'mode','helpWindow','helpArticle','helpList','helpCategories','helpSearch','helpOpen',
  'helpCurrent','helpClose','helpAbout','helpStop','boxStop','finish'])controls[id]=el('div','')
controls.projectMenu.hidden=true
const $=id=>controls[id]
const bind=(id,fn)=>controls[id].click=fn
let view='wave', tech='cv', playing=false
const signalInput={active:false}
const deviceQueue={active:false}
const files=[['真实样品','E',1,null,'CV']]
const checked=()=>[0]
const row=()=>structuredClone(fixture.row)
const experiment=JSON.stringify(fixture.row)
const time=s=>s+' s'
const document={activeElement:null,createElement:tag=>el(tag,''),handlers:{},
  addEventListener(k,fn){this.handlers[k]=fn}}
let lastGuard
const guard=fn=>{lastGuard=fn()}
let language='zh-CN'
const uiLanguage={label:(zh,en)=>language==='zh-CN'?zh:en}
const calls=[]
const api=async(command,params)=>{
  calls.push([command,structuredClone(params)])
  if(command==='guide') return structuredClone(fixture[params.language])
  if(command==='guideSetting') {assert.equal(JSON.stringify(params),experiment);return structuredClone(fixture.summary)}
  if(command==='estimate' && params.rule==='reverse') return structuredClone(fixture.reverse)
  if(command==='estimate'){ assert.equal(params.rule,'ac'); return structuredClone(fixture.estimate) }
  throw Error('Unexpected bridge command '+command)
}
const delay=()=>new Promise(r=>setTimeout(r,15))
const button=(list,topic)=>list.querySelectorAll('button').find(n=>n.dataset.topic===topic)
const search=q=>{controls.helpSearch.value=q;controls.helpSearch.oninput()}
const article=()=>controls.helpArticle
`,ctx)
vm.runInContext(fs.readFileSync(path.join(root,'voltlab/ui/scripts/shell/guide.js'),'utf8'),ctx)
;(async()=>{
 await vm.runInContext(`(async()=>{
  helpDesk.attach()
  // Never cover a pending operator action, including while a guide request resolves.
  const waitForGuide=helpDesk.open()
  deviceQueue.active=true
  controls.box.open=true
  await waitForGuide
  assert(!controls.helpWindow.open)
  await helpDesk.open()
  assert(!controls.helpWindow.open)
  controls.box.open=false
  await helpDesk.open()
  assert(!controls.helpWindow.open)
  deviceQueue.active=false
  // The registered F1 action must display the correct active method in Chinese.
  document.handlers.keydown({key:'F1',preventDefault(){},stopPropagation(){}})
  await lastGuard;await delay()
  assert(controls.helpWindow.open); assert.equal(article().dataset.topic,'method-cv')
  assert.match(article().textContent,/循环伏安/)
  assert.equal(controls.helpCategories.children.length,3)
  search('双阶跃反向扩散电流');button(controls.helpList,'calc-reverse').click()
  await delay()
  assert.match(article().textContent,/反向电流/)
  assert(fixture.reverse.value<0)
  assert.equal(article().querySelectorAll('strong').at(-1).textContent,
    Number(fixture.reverse.value.toPrecision(7))+' µA')
  assert.equal(calls.filter(x=>x[0]==='estimate').at(-1)[1].values.forward,'0.5')
  // Query English aliases even in Chinese mode. Open the actual OPJU operation.
  search('project events');button(controls.helpList,'plots').click()
  assert.match(article().textContent,/原生 Origin 工程 OPJU/)
  assert.match(article().textContent,/不应改变安全设置/)
  controls.helpClose.click()
  assert(!controls.helpWindow.open)
  language='en-navigation-preview'
  await controls.helpOpen.click();await delay()
  assert.equal(article().dataset.topic,'method-cv')
  assert.match(article().textContent,/Cyclic voltammetry/)
  assert.match(article().textContent,/Current plan preview/)
  assert.match(article().textContent,/original Chinese text/)
  assert.equal(controls.helpCategories.children.length,3)
  assert.equal(controls.helpCategories.children[0].textContent,'Help')
  // Query Chinese aliases in the English UI, without changing the selected data.
  search('阶段快照');button(controls.helpList,'record').click()
  assert.match(article().textContent,/Stage snapshot and retention/)
  assert.match(article().textContent,/without pausing acquisition/)
  search('CHI CV TXT');button(controls.helpList,'tables').click()
  assert.match(article().textContent,/can be saved directly as TXT/)
  assert.match(article().textContent,/60-point Imp FT.*matching original CHI TXT template.*template-free writing or direct BIN writing/)
  search('small-amplitude AC');button(controls.helpList,'calc-ac').click()
  await delay()
  assert.match(article().textContent,/Small-amplitude AC peak current/)
  assert.match(article().textContent,/First-harmonic peak magnitude/)
  assert.match(article().textContent,/small-amplitude assumption/)
  const expect=fixture['en-navigation-preview'].find(x=>x.id==='calc-ac').calculator.fields
  const first=article().querySelectorAll('input')
  assert.equal(JSON.stringify(first.map(f=>[f.name,f.value])),JSON.stringify(expect.map(f=>[f.key,f.example])))
  assert.equal(JSON.stringify(calls.filter(x=>x[0]==='estimate').at(-1)[1].values),
    JSON.stringify(Object.fromEntries(expect.map(f=>[f.key,f.example]))))
  const firstValue=article().querySelectorAll('strong').at(-1).textContent
  controls.helpClose.click();language='zh-CN'
  await helpDesk.open('calc-ac');await delay()
  assert.match(article().textContent,/小振幅交流峰电流/)
  assert.equal(article().querySelectorAll('strong').at(-1).textContent,firstValue)
  assert.equal(controls.helpCategories.children[0].textContent,'使用')
  assert.equal(controls.helpCategories.children.length,3)
  assert.equal(JSON.stringify(fixture.row),experiment)
  assert.deepEqual(checked(),[0]);assert.equal(files[0][0],'真实样品')
  controls.helpClose.click()
  signalInput.active=true;signalInput.device=true;signalInput.record='a';playing=true
  document.handlers.keydown({key:'F1',preventDefault(){},stopPropagation(){}})
  await lastGuard
  assert.equal(article().dataset.topic,'capture')
  assert.match(article().textContent,/采集、实时分析与目录监测/)
  assert.match(article().textContent,/标记当前时刻.*独立窗口.*等待设备退出确认/)
  assert.doesNotMatch(article().textContent,/离线分块接收|内置电阻检查/)
  assert(signalInput.active && playing) // Showing help does not stop or restart capture.
  let stops=0
  controls.finish.click=()=>stops++
  assert.equal(controls.helpStop.textContent,'停止测量')
  controls.helpStop.onclick()
  assert.equal(stops,1)
  assert(!controls.helpWindow.open)
  deviceQueue.active=true
  await helpDesk.open()
  assert.equal(controls.helpStop.textContent,'停止序列')
  const oldStop=controls.helpStop.onclick
  signalInput.record='b'
  oldStop()
  assert.equal(stops,1)
  helpDesk.transition()
  assert(!controls.helpWindow.open && controls.helpStop.hidden)
  controls.box.open=true
  helpDesk.exposeStop('box','boxStop')
  await helpDesk.open()
  assert(!controls.helpWindow.open && !controls.boxStop.hidden)
  controls.boxStop.onclick()
  assert(!controls.box.open && stops===2)
  assert.deepEqual(calls.filter(x=>x[0]==='guide').map(x=>x[1].language),
    ['zh-CN','en-navigation-preview','zh-CN'])
  controls.helpClose.click()
 })()`,ctx)
})().catch(e=>{console.error(e);process.exitCode=1})
