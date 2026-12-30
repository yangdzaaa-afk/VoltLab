'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const root = process.argv[2]
const ctx = vm.createContext({assert})
vm.runInContext(`
let language='zh-CN', view='curve', playing=false
const uiLanguage={label:(zh,en)=>language==='zh-CN'?zh:en}
const document={querySelectorAll:()=>[checkbox]}
const files=[['原始科研样品','E',120,50,'CV',null,{sessionReceived:'device'}]]
const checkbox={value:'0',checked:true,title:''}
const labels=[{textContent:'原始说明'},{textContent:'本次设备采集'}]
const body={title:'',querySelectorAll:()=>labels}
const row={hidden:false,querySelector:tag=>tag==='button'?body:checkbox}
const modeText={nodeType:3,nodeValue:'Tafel 斜率'}
const modeButton={dataset:{mode:'tafel'},childNodes:[modeText]}
const basisOption={textContent:'',value:'recorded'}
const refOption={textContent:'',value:''}
const controls={
  files:{children:[row]},libraryScope:{value:'all',options:[{},{},{}]},
  filter:{value:'原始科研样品'},libraryFilterStatus:{hidden:false},
  selected:{textContent:''},plotName:{textContent:'作者自定科研标题'},
  connect:{textContent:''},same:{title:''},toQuant:{textContent:''},mode:{value:'tafel'},
  modes:{querySelectorAll:()=>[modeButton]},
  options:{elements:{basis:{value:'recorded',querySelector:()=>basisOption},eq:{value:'0.60'},low:{value:'-0.40'}}},
  kind:{value:'total',querySelector:()=>refOption},area:{value:'0.196'},
  recordedArea:{textContent:'',title:''}
}
const $=id=>controls[id]
const text=(id,value)=>controls[id].textContent=value
const desk={decorate(){}}
const source=JSON.stringify(files)
`,ctx)
for(const file of ['library_filter.js','library.js'])
  vm.runInContext(fs.readFileSync(path.join(root,'voltlab/ui/scripts/shell',file),'utf8'),ctx)
vm.runInContext(`
language='en-navigation-preview'
localizeFileLibrary()
assert.equal(modeText.nodeValue,'Tafel slope')
assert.equal(controls.plotName.textContent,'作者自定科研标题')
assert.equal(controls.filter.value,'原始科研样品')
assert.equal(controls.area.value,'0.196')
assert.equal(controls.options.elements.eq.value,'0.60')
assert.equal(controls.options.elements.low.value,'-0.40')
assert.equal(controls.options.elements.basis.value,'recorded')
assert.equal(controls.mode.value,'tafel')
assert.equal(checkbox.checked,true)
assert.match(body.title,/原始科研样品/)
assert.equal(labels[1].textContent,'Device acquisition this session')
assert.equal(JSON.stringify(files),source)
controls.plotName.textContent='电位–电流'
localizeFileLibrary()
assert.equal(controls.plotName.textContent,'Potential–current')
language='zh-CN'
localizeFileLibrary()
assert.equal(controls.plotName.textContent,'电位–电流')
assert.equal(modeText.nodeValue,'Tafel 斜率')
assert.equal(labels[1].textContent,'本次设备采集')
assert.equal(controls.filter.value,'原始科研样品')
assert.equal(controls.options.elements.eq.value,'0.60')
assert.equal(JSON.stringify(files),source)
`,ctx)
