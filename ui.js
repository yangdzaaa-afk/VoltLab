'use strict'
const $=id=>document.getElementById(id)
const text=(id,s)=>$(id).textContent=s
function el(tag,t){const n=document.createElement(tag);n.textContent=t;return n}
function btn(t,fn){const b=el('button',t);b.type='button';b.onclick=()=>guard(fn);return b}
function status(s,error=false){text('status',s);$('status').classList.toggle('error',error)}
function issue(e){status(e.message,true);if($('box').open)text('feedback',e.message)}
async function guard(fn){try{await fn()}catch(e){issue(e)}}
async function api(cmd,p=null){
 const r=await window.pywebview.api.call(cmd,p)
 if(!r.ok)throw Error(r.error)
 return r.value
}
function bind(id,fn){$(id).onclick=e=>{e.preventDefault();guard(fn)}}
function dialog(title,body){
 text('title',title);text('feedback','');$('body').replaceChildren(...body)
 if(!$('box').open)$('box').showModal()
}
function line(label,node){
 const div=el('div','');div.className='line';div.append(el('label',label),node);return div
}
function select(pairs){
 const s=el('select','')
 for(const [v,l] of pairs)s.add(new Option(l,v))
 return s
}
function signed(v){return (v>=0?'+':'')+v.toFixed(4)}
function time(s){return s==null?'—':s>=60?Math.floor(s/60)+' min '+(s%60).toFixed(1)+' s':+s.toFixed(5)+' s'}
let groups,methods,defs,codes,tech='cv',queue=[],edit=-1,files=[],view='wave',revision=0,timer,watching=false,busy=false
const code=k=>codes[k]||k.toUpperCase()
const ref=()=>Object.fromEntries(['kind','offset','ph','temp'].map(k=>[k,$(k).value]))
const fields=()=>Object.fromEntries(new FormData($('form')))
const row=()=>({name:$('name').value.trim(),ref:ref(),tech,basis:$('basis').value,fields:fields()})
function reflayout(){
 const k=$('kind').value
 $('manual').hidden=!['total','she'].includes(k)
 $('temp').disabled=$('ph').disabled=k==='total'
 $('offset').title=k==='total'?'RHE 减原始电位，已含 pH 项':'参比相对 SHE 的电位，尚未加 pH 项'
}
function method(k,values={}){
 tech=k
 const [title,keys]=methods[k]
 text('caption',code(k)+'　'+title)
 $('inputs').replaceChildren()
 for(const key of keys){
  const [label,initial]=defs[key]
  const node=key==='pn'?select([['p','正向'],['n','负向']]):el('input','')
  node.name=key;node.value=values[key]??initial
  node.id='field_'+key
  const wrap=line(label,node)
  wrap.firstChild.htmlFor=node.id
  if(key==='charge')node.placeholder='选填'
  $('inputs').append(wrap)
 }
 $('methods').replaceChildren()
 const quick=['cv','lsv','it','ca','eis','ocp','cp']
 if(!quick.includes(k))quick[6]=k
 for(const key of quick){
  const button=btn('',()=>pick(key))
  button.append(el('b',code(key)),{cv:'循环',lsv:'线扫',it:'恒电位',ca:'计时',eis:'阻抗',ocp:'开路',cp:'恒流'}[key]||'当前')
  if(key===k)button.className='selected'
  $('methods').append(button)
 }
 $('methods').append(btn('全部 31 项 ›',catalog))
}
function catalog(){
 const body=[]
 for(const [name,items] of Object.entries(groups)){
  body.push(el('h2',name))
  for(const [k,t] of items)body.push(btn(code(k)+' '+t,()=>{$('box').close();pick(k)}))
 }
 dialog('实验方法 · 离线编排',body)
}
function pick(k){
 edit=-1;method(k);text('enqueue','加入实验序列')
 $('name').value=code(k)+'_'+String(queue.length+1).padStart(2,'0')
 switchView('wave')
}
function lower(jobs){
 $('replay').hidden=jobs||!files.length; $('queue').hidden=!jobs;$('files').hidden=jobs;$('clear').hidden=jobs
 $('errors').hidden=jobs
 for(const id of ['jobs','datasets'])$(id).classList.toggle('selected',jobs===(id==='jobs'))
 text('total',jobs?queue.length+' 项':files.length+' 个文件')
}
function switchView(v){
 view=v
 for(const id of ['wave','curve'])$(id).classList.toggle('selected',v===id)
 lower(v==='wave');schedule(0)
}
function payload(){
 return {ids:Array.from(document.querySelectorAll('#files input:checked'),n=>+n.value),
 o:{...Object.fromEntries(new FormData($('options'))),area:$('area').value,limit:$('limit').value,ref:ref()}}
}
function schedule(ms=220){
 clearTimeout(timer)
 const r=++revision
 for(const id of ['xlsx','png','pdf'])$(id).disabled=true
 $('plot').removeAttribute('src');$('empty').hidden=false
 text('empty','正在更新…');text('readout','');text('notes','');text('shift','RHE …')
 text('source',view==='wave'?'设定值 · 未采集':'文件数据')
 timer=setTimeout(async()=>{
  try{
   const shift=await api('reference',ref())
   if(r!==revision)return
   text('shift','RHE = E参比 '+signed(shift)+' V')
   if(view==='wave'){
    const d=await api('wave',row())
    if(r!==revision)return
    image(d.img)
    text('resultTitle','电位对照 / V')
    const table=el('table','')
    table.innerHTML='<tr><th>设定</th><th>RHE</th><th>参比</th></tr>'
    for(const [key,vs] of Object.entries(d.values)){
     const tr=table.insertRow()
     for(const s of [defs[key][0].split(' /')[0],...vs.map(v=>v.toFixed(4))])tr.insertCell().textContent=s
    }
    if(Object.keys(d.values).length)$('notes').append(table)
    else text('notes','当前方法无固定电位设定')
    $('readout').append(el('b',code(tech)),el('span',d.note),el('b',time(d.duration)))
    text('hint','波形为离线方案。电位均以 RHE 显示。改变参比条件时，保持所选输入标度的数值。')
    status('离线编排　·　'+methods[tech][0]+'　·　'+d.axis)
   }else{
    text('resultTitle','分析结果')
    text('hint','所选文件共用顶部参比条件。BIN 轴和通道按样本解析，请与原厂核对。回看按点数截取，导出请回到 100%。')
    const p=payload()
    if(!p.ids.length){text('empty','打开 BIN、TXT 或 CSV 查看曲线\n也可以监测目录，保存后自动加载新 BIN');status('等待数据');return}
    const [img,notes,names,last,labels]=await api('preview',p)
    if(r!==revision)return
    image(img);text('notes',notes.join('\n\n'))
    text('source',(+p.o.limit<100?'回看 '+p.o.limit+'% · ':'')+names.length+' 条曲线')
    $('readout').append(el('span','曲线 1 末点'),el('b',last[0][0].toPrecision(5)),el('b',last[0][1].toPrecision(5)))
    for(const id of ['xlsx','png','pdf'])$(id).disabled=+p.o.limit<100
    status(labels.join('　/　')+'　　'+names.map((n,i)=>(i+1)+' · '+n).join('　'))
   }
  }catch(e){if(r===revision){text('empty',e.message);issue(e)}}
 },ms)
}
function image(src){$('empty').hidden=true;$('plot').src='data:image/svg+xml;base64,'+src}
function table(rows,info){
 queue=rows;edit=-1;text('enqueue','加入实验序列')
 $('queue').innerHTML='<tr><th>名称</th><th>方法</th><th>条件</th><th>时长</th><th>操作</th></tr>'
 if(!rows.length){
  const td=$('queue').insertRow().insertCell();td.colSpan=5
  td.append(btn('添加当前实验',()=>submit()),'　',btn('批量扫速 / 重复',series))
 }
 rows.forEach((r,i)=>{
  const tr=$('queue').insertRow()
  for(const t of [r.name,code(r.tech),info[i].note,time(info[i].duration)])tr.insertCell().textContent=t
  const ops=tr.insertCell()
  ops.append(btn('编辑',()=>{
   edit=i;method(r.tech,r.fields)
   for(const k of ['kind','offset','temp','ph'])$(k).value=r.ref[k]??''
   reflayout();$('basis').value=r.basis;$('name').value=r.name;text('enqueue','保存修改');switchView('wave')
  }),btn('移除',()=>replace(rows.filter((_,j)=>j!==i))))
  if(i)ops.append(btn('↑',()=>{let a=rows.slice();a.splice(i,1);a.splice(i-1,0,r);return replace(a)}))
 })
 lower(true)
}
async function replace(rows){
 const data=rows.length?await api('queue',rows):[]
 table(rows,data)
 $('name').value=code(tech)+'_'+String(queue.length+1).padStart(2,'0')
}
async function submit(){
 const a=queue.slice();a[edit<0?a.length:edit]=row()
 await replace(a);status('已保存实验条件和参比设置')
}
function series(){
 const n=el('input','');n.value='3'
 const rates=el('input','');rates.value='10,20,40,60,80,100'
 const scan='v' in fields()
 const use=select([['repeat','重复当前条件'],...(scan?[['rates','不同扫速']]:[])])
 const input=line('重复次数',n),ratesLine=line('扫速 / mV s⁻¹',rates)
 ratesLine.hidden=true
 use.onchange=()=>{input.hidden=use.value==='rates';ratesLine.hidden=!input.hidden}
 dialog('批量加入序列',[line('方式',use),input,ratesLine,btn('加入序列',async()=>{
  const count=Number(n.value)
  if(use.value==='repeat'&&(!Number.isInteger(count)||count<1||count>500))throw Error('重复次数限 1 至 500')
  const a=use.value==='rates'?rates.value.replaceAll('，',',').split(','):Array(count).fill(null)
  const rows=a.map((v,i)=>{const r=row();if(v!==null)r.fields.v=v.trim();r.name+='_'+(i+1);return r})
  await replace([...queue,...rows]);$('box').close()
 })])
}
function drawFiles(list,ids,errors){
 $('limit').value=100;text('pct','100%');files=list;$('files').replaceChildren()
 list.forEach(([name,k,n],i)=>{
  const label=el('label',''),c=el('input','')
  c.type='checkbox';c.checked=ids.includes(i);c.value=i;c.onchange=()=>switchView('curve')
  label.append(c,' '+name+'　',el('small',({E:'电位–电流',t:'时间–电流',V:'时间–电位',C:'电量',Z:'阻抗',ZE:'电位–阻抗',ZT:'时间–阻抗',index:'序号',Q:'频移'})[k]+'　'+n+' 点'));$('files').append(label)
 })
 text('errors',errors.join('\n'));switchView('curve')
}
async function stop(){
 if(watching)await api('stop')
 watching=false;text('watch','监测 BIN 目录');text('live','仪器采集未接通')
}
async function tick(){
 if(!watching||busy)return
 busy=true
 try{
  const result=await api('tick')
  if(!result||!watching)return
  const [list,ids,errors]=result
  if(ids.length){
   const k=list[ids.at(-1)][1]
   drawFiles(list,[...payload().ids,...ids].filter(i=>list[i][1]===k),errors)
  }else{lower(false);text('errors',errors.join('\n'));status(errors.join(' / '),true)}
 }finally{busy=false}
}
function mode(v){
 $('mode').value=v
 for(const k of ['tafel','cap'])document.querySelectorAll('.'+k).forEach(n=>n.hidden=k!==v)
 $('modes').replaceChildren()
 for(const [k,t] of Object.entries({raw:'曲线 / 极值',tafel:'Tafel',cap:'Cdl / ECSA',eis:'阻抗拟合',bode:'Bode 幅值',phase:'Bode 相位'})){
  const b=btn(t,()=>{mode(k);switchView('curve')})
  b.classList.toggle('selected',k===v);$('modes').append(b)
 }
}
async function ports(){
 dialog('CHI660E · USB 串口',[el('p','正在读取本机设备列表…')])
 const [report,choices]=await api('ports')
 if(!$('box').open)return
 const nodes=[el('p',report),el('p','串口列表仅反映本机。未接通实验采集，不能通过此界面开始或停止实验。')]
 if(choices.length){
  const port=select([['','请选择'],...choices.map(v=>[v,v])])
  const baud=select([['','请选择'],['115200','115200'],['19200','19200']])
  nodes.push(line('已核实的仪器端口',port),line('波特率',baud),
   el('p','测试会主动发送 55 和 AA 两个握手字节。请先确认设备为空闲的 660E，断开电解池，关闭其他串口程序。'),
   btn('测试握手',async()=>{
    if(!port.value||!baud.value)throw Error('请选择端口和速率')
    if(!confirm('确认所选端口属于空闲的 CHI660E 并发送握手？'))return
    text('feedback',await api('probe',{port:port.value,baud:+baud.value,confirmed:true}))
   }))
 }
 $('body').replaceChildren(...nodes)
}
function tools(){
 dialog('兼容工具',[el('p','仅用于旧版 CV / LSV 流程。会按各项保存的参比条件换算为原始电位。'),
 btn('单项参数宏',async()=>{if(queue.length!==1)throw Error('限单项');text('feedback',await api('params',queue))}),
 btn('批量宏',async()=>{if(confirm('含 run，原厂执行会启动实验。仅导出文件？'))text('feedback',await api('batch',queue))}),
 el('p','预置参比适用于 0–60 °C，按 Metrohm 参比表线性插值。总偏移已含 pH，使用该模式不会重复换算。表值仅供估算，请优先使用实测校准。')])
}
async function init(){
 ;[groups,methods,defs,codes]=await api('catalog')
 $('limit').oninput=()=>{text('pct',$('limit').value+'%');schedule(90)}
 bind('ports',ports);bind('more',tools)
 bind('wave',()=>switchView('wave'));bind('curve',()=>switchView('curve'))
 bind('jobs',()=>lower(true));bind('datasets',()=>lower(false))
 bind('series',series)
 bind('save',async()=>status(await api('savequeue',queue)))
 bind('load',async()=>{
  if(queue.length&&!confirm('替换当前实验序列？'))return
  const rows=await api('load');if(rows)await replace(rows)
 })
 bind('open',async()=>{
  await stop()
  const [list,errors]=await api('open')
  const ids=payload().ids
  for(let i=files.length;i<list.length;i++){
   if(/ · (分量|Re$|Im$|通道 [234])/.test(list[i][0]))continue
   if(!ids.length||list[ids[0]][1]===list[i][1])ids.push(i)
  }
  drawFiles(list,ids,errors)
 })
 bind('watch',async()=>{
  if(watching)return stop()
  const folder=await api('watch')
  if(folder){watching=true;text('live','监测已保存的 BIN · '+folder);text('watch','停止监测');switchView('curve')}
 })
 bind('clear',async()=>{await stop();await api('clear');drawFiles([],[],[])})
 for(const k of ['xlsx','png','pdf'])bind(k,async()=>status(await api(k,payload())))
 $('strip').oninput=()=>{reflayout();schedule()}
 $('form').oninput=()=>view==='wave'?schedule():switchView('wave')
 $('form').onsubmit=e=>{e.preventDefault();guard(submit)}
 $('options').onsubmit=e=>e.preventDefault()
 $('options').oninput=()=>view==='curve'?schedule():switchView('curve')
 let prior='rhe'
 $('basis').onfocus=()=>{prior=$('basis').value}
 $('basis').onchange=async()=>{
  const next=$('basis').value
  if(prior===next)return
  try{
   const shift=await api('reference',ref())*(next==='raw'?-1:1)
   const adjust=v=>String(+(Number(v)+shift).toFixed(9))
   for(const node of $('inputs').querySelectorAll('input')){
    if(['ei','ef','el','eh','e3'].includes(node.name)&&node.value.trim())node.value=adjust(node.value)
    if(node.name==='steps')node.value=node.value.replaceAll('，',',').split(',').map(s=>{const [v,t]=s.split(':');return adjust(v)+':'+t}).join(',')
   }
   prior=next;schedule(0)
  }catch(e){$('basis').value=prior;issue(e)}
 }
 mode('raw');method('cv');table([],[]);switchView('wave')
 setInterval(()=>guard(tick),1800)
}
window.addEventListener('pywebviewready',()=>guard(init))
