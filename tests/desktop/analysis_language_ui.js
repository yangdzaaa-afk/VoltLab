// Exercise the production action handlers with a small DOM and synthetic bridge.
// No sample data, path or record is accessed outside the harness.
'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const root = process.argv[2]
const context = vm.createContext({ assert, structuredClone, console, Promise, setTimeout:()=>0, clearTimeout(){} })
vm.runInContext(`
let lang = 'zh-CN'
const uiLanguage = { label: (zh, en) => lang === 'zh-CN' ? zh : en }
const nodes = new Map(), buttons = [], fields = new Map()
let lastDialog = null, schedules = 0, usbPreview = false
class FakeNode {
  constructor(tag, content='') {
    this.tag = tag; this.content = String(content); this.children=[];this.childNodes=[]
    if (content !== '') this.childNodes.push({nodeType:3,nodeValue:String(content),textContent:String(content)})
    this.attributes={}; this.value=''; this.open=false; this.isConnected=true; this.hidden=false
    this.classList={contains(){return false},toggle(){},remove(){},add(){}}
    this.style={setProperty(){}}
    this.dataset={}
  }
  set id(value){this._id=value;nodes.set(value,this)}
  get id(){return this._id}
  set value(v){this._value=String(v)}
  get value(){return this._value??''}
  checkValidity(){return true}
  focus(){}
  select(){}
  append(...xs){xs.forEach(x=>{this.children.push(x);this.childNodes.push(x);x.parentElement=this})}
  replaceChildren(...xs){this.children=[];this.childNodes=[];this.content='';this.append(...xs)}
  before(n){n.isConnected=true}
  insertAdjacentElement(where,n){n.isConnected=true}
  setAttribute(n,v){this.attributes[n]=v}
  hasAttribute(){return true}
  get textContent(){return this.content}
  set textContent(v){this.content=String(v)}
  get firstChild(){return this.childNodes[0]}
  get lastElementChild(){return this.children.at(-1)}
  get firstElementChild(){return this.children[0]}
  get options(){return this.children}
  get selectedIndex(){return Math.max(0,this.children.findIndex(x=>x.value===this.value))}
  set selectedIndex(i){this.value=this.children[i]?.value??''}
  get selectedOptions(){return [this.children[this.selectedIndex]]}
  add(n){this.append(n);if(this.children.length===1)this.value=n.value}
  querySelectorAll(s){
    return this.children.flatMap(n=>[
      ...(s==='[name]'&&n.name?[n]:[]),...n.querySelectorAll(s)])
  }
  querySelector(s){return this.querySelectorAll('[name]').find(n=>s.includes(n.name))}
  createTHead(){const n=el('thead','');this.append(n);return n}
  createTBody(){const n=el('tbody','');this.append(n);return n}
  insertRow(){const n=el('tr','');this.append(n);return n}
  insertCell(){const n=el('td','');this.append(n);return n}
  click(){this.onclick?.()}
  addEventListener(){}
  removeAttribute(){}
  close(){this.open=false}
  showModal(){this.open=true}
}
function el(tag,content){return new FakeNode(tag,content)}
function $(id){if(!nodes.has(id))nodes.set(id,el('div',''));return nodes.get(id)}
function text(id,v){$(id).textContent=v}
function btn(t,fn){const n=el('button',t);n.onclick=fn;buttons.push(n);return n}
class Option extends FakeNode{
  constructor(label,value){super('option',label);this.value=String(value)}
}
function select(pairs){const n=el('select','');for(const [value,label] of pairs)n.add(new Option(label,value));return n}
function line(label,field){const n=el('div','');n.append(el('label',label),field);return n}
function dialog(title,body){lastDialog={title,body};$('box').showModal()}
function field(name){if(!fields.has(name)){const n=el('input','');n.name=name;line(name,n);fields.set(name,n)}return fields.get(name)}
$('styleForm').elements={namedItem:field}
$('options').elements={basis:{value:'original'}}
$('transform').value='derivative'
$('mathOp').value='add'
field('series').value='[]'
field('xLabel').value='中文坐标标题'
field('xmin').value='-0.5'
const files=[['数据处理','E',2,20,'CV']]
let selection=[0], view='curve', activeKind='E', playing=false, methods={}, tech='cv'
let axes={ labels:['电位 / V','Current (A)'],x:[0,1],y:[0,1],traces:[
  {name:'数据处理',which:0,alias:'清空',defaultLabel:'原始数据',color:'#abcdef',defaultColor:'#abcdef',line:'solid',marker:'circle',label:'原始数据'}
] }
const document={createTextNode:s=>el('text',s),addEventListener(){},querySelector(){return null},body:{classList:{contains(){return false}}}}
const window={addEventListener(){}}
const styles={}
const status=()=>{}
const bind=(id,fn)=>{$(id).onclick=fn}
const guard=fn=>fn()
const formSet=()=>{}
const schedule=()=>{schedules++}
const checked=()=>selection
const baselineCalls=[], pointCalls=[]
const baselineBench=(...args)=>({stamp(){},update(){baselineCalls.push(args[2].value)}})
const pointBench=(...args)=>({stamp(){},update(){pointCalls.push(args[2].value)}})
const calls=[]
async function api(cmd,req){
  calls.push([cmd,req])
  if(cmd==='checkRecipe') return true
  if(cmd==='readPlotStyle') return {}
  if(cmd==='chiExportPreview') return {usb:usbPreview,warningEn:'VoltLab sample USB. TXT export time only. Auto range.',method:'CV',points:2,name:'demo',conditions:'Segment = 2',direct:true,warning:'',token:'raw'}
  if(cmd==='chiExport') return null
  if(cmd==='dataTable') return {start:0,total:2,rows:[[0.1,0.002],[0.2,0.003]],options:['数据处理'],headers:['E/V','清空'],name:'数据处理',meta:{'格式':'VoltLab 原始 CSV/1','SHA-256':'abcd','来源':'原名'}}
  throw Error(cmd)
}
const payload=()=>({ids:[0],o:{basis:'original',area:'',limit:100,paper:{unit:'A'}}})
`,context)
for (const relative of ['plots/appearance.js','plots/annotations.js','plots/panels.js','plots/stages.js','workflow/editor.js','workflow/conversion.js','workflow/grid.js']) {
  vm.runInContext(fs.readFileSync(path.join(root,'voltlab/ui/scripts',relative),'utf8'),context)
}
;(async()=>await vm.runInContext(`(async()=>{
  await appearanceUI.attach()
  setupEditor()
  chartNotes.attach()
  chartNotes.sync()
  const legend=$('legendLabels')
  legend.value='rate'
  syncRecipe([0])
  function curveDialog(expected, lineLabel, markerLabel) {
    $('curveAppearance').click()
    assert.equal(lastDialog.title,expected)
    const rows=lastDialog.body.find(n=>n.id==='curveEdit')
    const row=rows.children[1].children
    assert.equal(row[0].textContent,'数据处理','user sample name stays literal')
    assert.equal(row[1].value,'清空','label is not translated as a UI word')
    assert.equal(row[3].value,'solid')
    assert.equal(row[4].value,'circle')
    assert.equal(row[3].options[1].textContent,lineLabel)
    assert.equal(row[4].options[2].textContent,markerLabel)
    return row
  }
  curveDialog('曲线和图例','实线','圆点')
  lang='en-navigation-preview'
  refreshAnalysisLanguage()
  assert.equal(legend.value,'rate')
  assert.equal(legend.options[1].textContent,'Scan rate (mV/s)')
  assert.equal(field('xmin').parentElement.firstChild.textContent,'X Minimum')
  curveDialog('Curves and legend','Solid','Circle')
  assert.equal(field('xLabel').value,'中文坐标标题')
  assert.equal(field('xmin').value,'-0.5')
  assert.equal(field('series').value,'[]')
  $('noteManager').click()
  assert.equal(lastDialog.title,'Annotations')
  $('noteDirect').click()
  assert.equal(lastDialog.title,'Add plot annotation')
  assert.equal($('noteText').attributes['aria-label'],'Annotation text')
  $('noteText').value='清空'
  $('noteSave').click()
  const storedAnnotations=JSON.stringify(chartNotes.settings())
  assert(chartNotes.settings().annotations.items[0].text==='清空')
  assert.equal(chartNotes.settings().annotations.items[0].x,0.5)
  lang='zh-CN'
  refreshAnalysisLanguage()
  assert.equal(JSON.stringify(chartNotes.settings()),storedAnnotations)
  $('noteManager').click()
  assert.equal(lastDialog.title,'图中标注')
  assert.equal($('noteList').children[0].children[0].textContent,'清空')
  lang='en-navigation-preview'
  panelView.open()
  assert.equal(lastDialog.title,'Compare panels')
  assert.equal($('panelLayout').options[0].value,'2x2')
  assert.equal($('panelLayout').options[0].textContent,'2 cols × 2 rows')
  assert.equal($('panelShared').options[1].value,'both')
  assert.equal($('panelSource').options[0].textContent,'CV · 数据处理')
  const stage={phased:true,voltage:true,unit:'mA',responseUnit:'V',phase:'CP',cycles:1,
    complete:1,groups:1,received:1,tailPercent:10,chargeBasis:'由原始电流估算',description:'原始描述',
    rows:[{step:1,level:0.2,mean:0.5,end:0.6,t0:0,t1:1,totalTime:1,first:1,last:2,n:2,planned:2,complete:true}]}
  const beforeStage=JSON.stringify(stage)
  const englishTable=stagePanel.full(stage).children[1]
  assert.equal(englishTable.children[0].children[0].children[0].textContent,'Program segment')
  assert.equal(englishTable.children[1].children[0].children.at(-1).textContent,'Complete')
  assert.equal(englishTable.children[1].children[0].children[6].textContent,'0.5')
  lang='zh-CN'
  const chineseTable=stagePanel.full(stage).children[1]
  assert.equal(chineseTable.children[0].children[0].children[0].textContent,'程序段')
  assert.equal(chineseTable.children[1].children[0].children.at(-1).textContent,'已收齐')
  assert.equal(JSON.stringify(stage),beforeStage)
  lang='en-navigation-preview'
  // User's choice remains a stable operation key and bridge payload.
  signalEditor('smooth')
  const panel=lastDialog.body[0]
  const bench=panel.children[0], menu=bench.children[1]
  assert.equal(lastDialog.title,'Data processing · 1 input')
  assert.equal(menu.value,'smooth')
  assert.equal(menu.options[0].textContent,'Least-squares smoothing')
  await buttons.findLast(x=>x.textContent==='Apply to curves').click()
  assert.equal(calls.at(-1)[0],'checkRecipe')
  assert.equal(JSON.stringify(calls.at(-1)[1].o.recipe),JSON.stringify([{op:'smooth',points:'9'}]))
  const saved=JSON.stringify(recipe)
  const oldEpoch=recipeEpoch, oldSchedules=schedules
  lang='zh-CN'
  refreshAnalysisLanguage()
  assert.equal(legend.options[1].textContent,'扫速（mV/s）')
  assert.equal(legend.value,'rate')
  assert.equal(field('xmin').parentElement.firstChild.textContent,'X 下限')
  assert(JSON.stringify(recipe)===saved && recipeEpoch===oldEpoch && schedules===oldSchedules)
  assert.equal($('editSignal').textContent,'数据处理 · 1')
  signalEditor('smooth')
  assert.equal(lastDialog.body[0].children[0].children[1].options[0].textContent,'最小二乘平滑')
  lang='en-navigation-preview'
  await openGrid()
  assert.equal(lastDialog.title,'Data table')
  const main=lastDialog.body[0], toolbar=main.children[0], sheet=main.children[1]
  assert.equal(toolbar.children[0].children[0].textContent,'Raw data')
  const grid=sheet.children[0].children[0]
  assert.deepEqual(grid.children[0].children[0].children.map(n=>n.textContent),['Point','E/V','清空'])
  assert.deepEqual(grid.children[1].children[0].children.map(n=>n.textContent),['1','0.1','0.002'])
  assert.equal(toolbar.children[1].options[0].textContent,'数据处理')
  const exchange=toolbar.children.find(n=>n.id==='gridChiTxt')
  assert.equal(exchange.textContent,'CHI raw TXT…')
  await toolbar.children[0].children[1].onclick()
  assert(exchange.hidden)
  await toolbar.children[0].children[0].onclick()
  assert(!exchange.hidden)
  await exchange.onclick()
  assert.equal(lastDialog.title,'CHI TXT exchange · Original columns')
  assert(lastDialog.body.some(n=>n.textContent==='Segment = 2'))
  await lastDialog.body.find(n=>n.textContent==='Confirm original record and save TXT…').onclick()
  assert.deepEqual(calls.at(-1),['chiExport',{ids:[0],token:'raw'}])
  usbPreview=true
  await exchange.onclick()
  assert(lastDialog.body.some(n=>n.textContent.includes('VoltLab sample USB') && n.textContent.includes('export time only')))
  usbPreview=false
  lang='zh-CN'
  await openGrid()
  assert.equal(lastDialog.title,'数据表')
  assert.equal(lastDialog.body[0].children[0].children[0].children[0].textContent,'原始数据')
  curveDialog('曲线和图例','实线','圆点')
})()`,context))().catch(e=>{console.error(e);process.exitCode=1})

const resultCtx=vm.createContext({assert})
vm.runInContext(`
let lang='en-navigation-preview'
const uiLanguage={label:(zh,en)=>lang==='zh-CN'?zh:en}
const el=(tag,textContent)=>({tag,textContent,children:[],append(...items){this.children.push(...items)}})
let attention=false
const box=el('div','')
box.classList={toggle(key,value){if(key==='attention')attention=value}}
box.replaceChildren=()=>{box.children=[]}
const $=()=>box
`,resultCtx)
vm.runInContext(fs.readFileSync(path.join(root,'voltlab/ui/scripts/plots/inspection.js'),'utf8'),resultCtx)
vm.runInContext(`
const check=['量程溢出 · 原始文件样品名清空']
renderChecks(check)
assert(attention)
assert.equal(box.children[0].textContent,'Range overflow · 1 item')
assert.equal(box.children[1].textContent,check[0])
assert.equal(metricLabel('斜率'),'Slope')
assert.equal(peakClass('S 形波'),'Sigmoidal wave')
assert.equal(peakClass('未识别标签'),'未识别标签')
lang='zh-CN'
renderChecks(check)
assert(attention)
assert.equal(box.children[0].textContent,'量程溢出 · 1 项')
assert.equal(metricLabel('斜率'),'斜率')
`,resultCtx)
