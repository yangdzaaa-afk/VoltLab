const paper=()=>Object.fromEntries(new FormData($('styleForm')))
let playing=false,paused=false,serial=0
let axes=null
function clearMetrics(){
 for(const n of $('files').querySelectorAll('.quickValues'))n.remove()
}
function quickValues(row,m){
 const values=el('div','')
 values.className='quickValues'
 const field=(prefix,label,unit)=>{
  const key=Object.keys(m).find(s=>s.startsWith(prefix+' / '))
  if(key&&m[key]!=null){
   const n=el('span',label+' ')
   n.append(el('b',Number(m[key].toPrecision(5))+' '+(unit||key.split(' / ')[1])))
   values.append(n)
  }
 }
 field('Ep','Ep')
 field('净峰高','净峰高')
 field('时间均值','均值')
 field('变化量','变化量')
 row.querySelector('button').append(values)
}
function display([img,notes,names,last,labels,geometry]){
 axes=geometry
 clearMetrics()
 const measuring=$('mode').value==='window'
 if($('mode').value==='transform'){
  text('plotName',$('transform').selectedOptions[0].textContent)
 }
 const scan=activeKind==='E'
 $('figure').classList.toggle('canPick',measuring&&!geometry.fit)
 if(measuring){
  const measuredCharge=geometry.metrics?.some(m=>m['有符号净电量 / C']!=null)
  const peakHelp='虚线连接两端，竖线为净峰高。'+(measuredCharge?'净电量保留正负号。':'当前通道不推算电量。')
  text('measureNote',geometry.warning||(geometry.fit?'等权线性拟合，X、Y 单位见图。切回原曲线可重新选区。':scan?peakHelp:'阴影为选定区间，端点线性插值。'))
  text('plotName',geometry.fit?'扫速关系':scan?'两点基线 · 第 '+$('segment').value+' 段 / '+geometry.segments:'区间统计')
  $('measureNote').classList.toggle('pending',!!geometry.warning)
  $('play').disabled=!playing&&!!geometry.warning
 }
 const colors=geometry.colors||[]
 const colorAt=i=>geometry.fit||$('mode').value==='cap'?null:colors[$('mode').value==='eis'?i*2+1:i]
 checked().forEach((id,i)=>{
  const row=$('files').children[id]
  if(measuring&&geometry.metrics?.[i])quickValues(row,geometry.metrics[i])
  if(colorAt(i))row.style.setProperty('--series',colorAt(i))
 })
 image(img);text('notes','')
 if($('mode').value==='autopeak')return autoResults(geometry.metrics,names,colors)
 for(const msg of notes){
  const [title,...detail]=msg.split(/ +·  +|\n/)
  const article=el('article','')
  article.append(el('b',title.trim()))
  const color=colorAt($('notes').childElementCount)
  if(color)article.style.setProperty('--series',color)
  for(const val of detail.flatMap(v=>v.split(' · '))){
   const pair=val.trim().match(/^(峰电位|净峰高|基线|净电量|区间电量|时间均值|变化量|斜率|截距|最小|对应电位|电量|原表电量|积分|Rs|Rct|C|RMSE|R²|Cdl|ECSA) (.*)$/)
   if(!pair){article.append(el('span',val));continue}
   const entry=(key,value)=>{const r=el('div','');r.append(el('small',key),el('strong',value));article.append(r)}
   if(pair[1]==='最小'&&pair[2].includes(' / 最大 ')){
    const [lo,hi]=pair[2].split(' / 最大 ')
    entry('最小',lo+' '+hi.split(' ').slice(1).join(' '));entry('最大',hi)
   }else entry(pair[1],pair[2])
  }
  $('notes').append(article)
 }
 text('readout','')
 const fmt=n=>+n.toPrecision(5)
 if(measuring){
  text('readout',geometry.warning?'拖选区间后显示结果':geometry.fit?'峰参数拟合 · '+checked().length+' 条曲线':scan?'按采集顺序分段　·　拖动可重新选择两端':'时间加权均值　·　拖动可重新选择区间')
  return
 }
 $('readout').append(el('span','首条曲线末点'))
 last[0].forEach((v,i)=>{
  const unit=labels[i].match(/\(([^()]*)\)$/)?.[1]||labels[i].split(' / ')[1]||''
  $('readout').append(el('b',fmt(v)+' '+unit))
 })
}
function freeze(on){
 playing=on
 for(const id of ['strip','windowBar','recipeBar','editSignal','set','library','analyze','lower','wave','curve','open','watch','load','save','archive','more','ports','speed','demo'])$(id).inert=on
 for(const id of ['png','pdf','xlsx','snapshot'])$(id).disabled=on
 $('limit').disabled=on;$('finish').hidden=!on
 $('play').textContent=on?'Ⅱ　暂停':'▶　回放'
}
async function poll(token){
 let seen=-1
 try{
  while(playing&&token===serial){
   const info=await api('poll',seen)
   if(!playing||token!==serial)return
   if(info.error)throw Error(info.error)
   if(info.frame)display(info.frame)
   if(info.waiting){
    clearMetrics();text('readout','')
    text('notes','等待更多数据 · '+info.waiting)
    $('plot').removeAttribute('src')
   }
   seen=info.points
   const pct=Math.floor(seen/info.total*100)
   $('limit').value=pct;text('pct',pct+'%')
   text('source',(paused?'已暂停':'文件回放')+' · '+seen.toLocaleString()+' 点')
   text('live','回放记录已写入 '+seen.toLocaleString()+' / '+info.total.toLocaleString()+' 点')
   if(info.state!=='running'){
    freeze(false);text('source','回放完成');schedule(0)
    text('live','回放已存档 · 未连接仪器')
    status('已保存全部点和分析条件，可在历史记录中重新打开')
    return
   }
   await new Promise(r=>setTimeout(r,115))
  }
 }catch(e){
  if(token===serial){
   await api('end',null).catch(()=>{})
   freeze(false);schedule(0);issue(e);text('live','回放异常，检查历史记录')
  }
 }
}
async function play(){
 if(playing){
  await api('pause',!paused);paused=!paused
  text('play',paused?'▶　继续':'Ⅱ　暂停')
  return
 }
 const p=payload()
 if(!p.ids.length||view!=='curve')throw Error('请先选择曲线')
 await stop()
 $('play').disabled=true
 try{
  const name=await api('begin',{...p,seconds:+$('speed').value})
  clearTimeout(timer);revision++
  paused=false;freeze(true)
  status('文件回放 · 按点数等比例推进 · '+name)
  text('hint','回放按文件顺序逐块写入。在历史记录中可打开已保存的部分。')
  $('plot').removeAttribute('src');text('notes','');text('readout','')
  clearMetrics()
  poll(++serial)
 }finally{$('play').disabled=false}
}
function formSet(form,data){
 for(const node of form.elements)if(node.name&&Object.hasOwn(data,node.name))node.value=data[node.name]
}
async function historyList(){
 const list=await api('recordings')
 const nodes=[el('p',list.length?'打开记录将恢复所选曲线、参比条件和图形设置。':'还没有记录。在数据分析中保存一次分析，或回放文件。')]
 for(const item of list){
  const name=item.file
  if(item.state==='unavailable'){nodes.push(el('p',name+' · 无法读取记录'));continue}
  const stamp=name.replace(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2}).*/,'$1-$2-$3  $4:$5:$6')
  const label=[item.plan,item.first,item.count+' 条',item.source==='analysis'?'分析':'回放',item.state!=='complete'?'未完成':''].filter(Boolean).join(' · ')
  const button=btn('',async()=>{
   await stop()
   const [[all,ids],o,state]=await api('restore',name)
   $('box').close()
   if(view!=='curve')switchView('curve')
   linked=o.conditionsFrom??null;text('connect',linked?'条件 · '+linked.name:'套用实验条件')
   $('options').reset();formSet($('options'),o);formSet($('styleForm'),o.paper)
   for(const k of ['kind','offset','temp','ph'])$(k).value=o.ref[k]??''
   $('area').value=o.area??''
   assignRecipe(ids,o.recipe);reflayout();mode(o.mode);drawFiles(all,ids,[],true)
   panel(false)
   text('live',state==='complete'?'已恢复 · '+stamp:'历史回放 · 不完整记录')
  })
  button.className='record';button.append(el('strong',label),el('small',stamp));nodes.push(button)
 }
 dialog('历史记录',nodes)
}
function panel(show){
 $('styleForm').hidden=!show;$('analysisBody').hidden=show
 $('analysisTab').classList.toggle('selected',!show)
 $('paperTab').classList.toggle('selected',show)
 $('analyze').scrollTop=0
}
function inspectPoints(){
 const box=$('canvas'),dot=el('div','')
 dot.id='cursor';box.append(dot);dot.hidden=true
 let seq=0,pending=false
 function hide(){dot.hidden=true;seq++}
 box.onmouseleave=hide
 box.onmousemove=async e=>{
  if(!$('selection').hidden||pending||playing||!axes||view!=='curve'||!$('plot').hasAttribute('src'))return
  const {width:w,height:h,left,top}=box.getBoundingClientRect()
  const scale=Math.min(w/$('plot').naturalWidth,h/$('plot').naturalHeight)
  const W=scale*$('plot').naturalWidth,H=scale*$('plot').naturalHeight
  const [u,v,du,dv]=axes.box
  const x0=(w-W)/2+u*W,y0=(h+H)/2-v*H
  const x=(e.clientX-left-x0)/(du*W),y=(y0-e.clientY+top)/(dv*H)
  if(x<0||x>1||y<0||y>1)return hide()
  const token=++seq,r=revision
  pending=true
  try{
   const pt=await api('point',{x,y,w:du*W,h:dv*H})
   if(token!==seq||r!==revision||playing)return
   if(!pt)return hide()
   dot.hidden=false
   dot.style.left=x0+pt[5]*du*W+'px';dot.style.top=y0-pt[6]*dv*H+'px'
   dot.classList.toggle('flip',pt[5]>.5)
   dot.dataset.value='曲线 '+pt[1]+' · 第 '+pt[2]+' 点  ( '+(+pt[3].toPrecision(6))+', '+(+pt[4].toPrecision(6))+' )'
  }catch(e){issue(e)}finally{pending=false}
 }
 new MutationObserver(hide).observe($('plot'),{attributes:true,attributeFilter:['src']})
}
function clearIntervalFields(){
 $('fromX').value=$('toX').value=''
 $('segment').value='1';$('relationship').value='curve'
}
function setupStudio(){
 setupInterval()
 inspectPoints()
 const paths={open:'M3 18V5h7l2 3h9v3M3 19l3-8h16l-3 8H3',load:'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',save:'M4 3h13l4 4v14H4zM8 3v6h8V3M8 21v-8h9v8',archive:'M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v6l4 2',more:'M4 6h5m4 0h7M4 12h10m4 0h2M4 18h3m4 0h9M9 4v4m8 2v4m-9 2v4'}
 for(const [id,d] of Object.entries(paths))$(id).insertAdjacentHTML('afterbegin','<svg stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7" viewBox="0 0 24 24"><path d="'+d+'"/></svg>')
 for(const key of ['x','y']){
  const row=el('div','')
  for(const [f,title] of [['min','下限'],['max','上限'],['step','间隔']]){
   const node=el('input','');node.name=key+f;node.placeholder='自动'
   const label=el('label',key.toUpperCase()+' '+title);label.append(node);row.append(label)
  }
  $('axes').append(row)
 }
 $('styleForm').oninput=()=>schedule()
 $('styleForm').onsubmit=e=>e.preventDefault()
 bind('defaults',()=>{$('styleForm').reset();schedule(0)})
 bind('all',catalog)
 bind('analysisTab',()=>panel(false));bind('paperTab',()=>panel(true))
 bind('focus',()=>{text('focus',document.body.classList.toggle('focus')?'收起':'展开')})
 bind('snapshot',async()=>{
  $('snapshot').disabled=true
  try{
   await api('snapshot',payload())
   text('live','分析已保存 · 可从历史记录重新打开')
  }finally{$('snapshot').disabled=false}
 })
 bind('archive',historyList);bind('play',play)
 bind('finish',async()=>{
  serial++
  try{await api('end',null)}finally{freeze(false);$('limit').value=100;text('pct','100%');schedule(0);text('live','已结束 · 返回源文件')}
 })
 bind('demo',async()=>{
  await stop()
  const [all,ids]=await api('examples')
  $('options').reset();mode('raw');panel(false)
  drawFiles(all,ids,[])
  text('live','本机 CV 示例 · 参比条件为界面设定')
 })
}

function setupInterval(){
 const box=$('canvas'),band=$('selection')
 let drag=null
 const clear=()=>{drag=null;band.hidden=true}
 const refresh=()=>{
  $('relationship').value='curve'
  schedule()
 }
 bind('resetWindow',()=>{
  $('fromX').value=$('toX').value=''
  refresh()
 })
 $('fromX').oninput=$('toX').oninput=refresh
 box.addEventListener('pointerdown',e=>{
  if(e.button!==0||playing||view!=='curve'||$('mode').value!=='window'||!axes||axes.fit||!$('plot').hasAttribute('src'))return
  const {width:w,height:h,left,top}=box.getBoundingClientRect()
  const img=$('plot')
  if(!img.naturalWidth)return
  const scale=Math.min(w/img.naturalWidth,h/img.naturalHeight)
  const W=scale*img.naturalWidth,H=scale*img.naturalHeight
  const [u,v,du,dv]=axes.box
  const x0=(w-W)/2+u*W,y0=(h+H)/2-(v+dv)*H
  const start=e.clientX-left-x0,y=e.clientY-top-y0
  if(start<0||start>du*W||y<0||y>dv*H)return
  drag={id:e.pointerId,left,x0,width:du*W,start,rev:revision}
  box.setPointerCapture(e.pointerId)
  Object.assign(band.style,{top:y0+'px',left:(x0+start)+'px',width:'0px',height:dv*H+'px'})
  band.hidden=false;$('cursor').hidden=true
  e.preventDefault()
 })
 const bounds=e=>{
  const {left,x0,width,start}=drag
  const end=Math.max(0,Math.min(width,e.clientX-left-x0))
  const xs=[Math.min(start,end),Math.max(start,end)]
  band.style.left=(x0+xs[0])+'px'
  band.style.width=(xs[1]-xs[0])+'px'
  const range=xs.map(t=>+(axes.x[0]+t/width*(axes.x[1]-axes.x[0])).toPrecision(7))
  text('readout',range.join('   –   ')+' '+$('axisUnit').textContent)
  return {range,pixels:xs[1]-xs[0]}
 }
 box.addEventListener('pointermove',e=>{
  if(!drag||drag.id!==e.pointerId)return
  if(drag.rev!==revision)return clear()
  bounds(e)
 })
 box.addEventListener('pointerup',e=>{
  if(!drag||drag.id!==e.pointerId)return
  if(drag.rev!==revision)return clear()
  const {range,pixels}=bounds(e)
  clear()
  if(pixels<4){text('readout','请横向拖动选择区间');return}
  $('fromX').value=range[0];$('toX').value=range[1]
  refresh()
 })
 box.addEventListener('lostpointercapture',clear)
 box.addEventListener('pointercancel',clear)
}

function autoResults(metrics,names,colors){
 const partial=playing||+$('limit').value<100
 const timed=files[checked()[0]]?.[1]==='t'
 const waves=metrics.some(m=>m['Ew / V']!=null)
 text('plotName',waves?'波位与波高':'自动寻峰')
 text('readout',(partial?'回放暂算 · ':'')+names.length+' 条曲线　'+metrics.length+(waves?' 处结果　·　波高取两条切线之差':' 个峰　·　虚线为基线，竖线为净峰高'))
 text('resultTitle',waves?'自动测量':'峰参数')
 text('measureNote',partial?'当前段尚未结束，峰和基线会随新数据变化。':timed?'按时间寻找峰顶。积分区间取两侧基线点，只累计峰方向的残差。':waves?'Ew 取两条切线之间的半波位置，iw 为该处两线之差。波位显示为 RHE。':'按原始电位寻峰，Ep 和 Eh 显示为 RHE。扩散峰只积至峰顶。')
 $('measureNote').classList.remove('pending')
 names.forEach((name,i)=>{
  const results=metrics.filter(m=>m['曲线']===i+1)
  const section=el('article','')
  section.style.setProperty('--series',colors[i])
  section.append(el('b',name))
  if(!results.length)section.append(el('p','未检出峰。请检查段长、峰方向和搜索宽度。'))
  const row=$('files').children[checked()[i]]
  const quick=el('div','')
  quick.className='quickValues peakQuick'
  const fmt=n=>Number(n.toPrecision(5))
  for(const m of results){
   const wave=m['Ew / V']!=null
   const unitKey=Object.keys(m).find(k=>k.startsWith(wave?'净波高 / ':'净峰高 / '))
   const unit=unitKey.split(' / ')[1]
   const height=fmt(m[unitKey])+' '+unit
   const ep=timed?fmt(m['tp / s'])+' s':fmt(m[wave?'Ew / V':'Ep / V'])+' V'
   const heading=el('div','')
   heading.className='peakHead'
   heading.append(el('small',(timed?'第 '+m['峰序号']+' 峰':'第 '+m['扫描段']+' 段')+' · '+m['方向']),el('small',m['峰形']))
   section.append(heading)
   const entry=(key,value)=>{
    const r=el('div','')
    r.append(el('small',key),el('strong',value));section.append(r)
   }
   if(wave){
    entry('波电位 Ew',ep)
    entry(unit.includes('cm')?'净波电流密度':'波电流 iw',height)
    if(unit.includes('cm'))entry('波电流 iw',fmt(m['iw / A']*1e6)+' µA')
   }else{
   if(timed){
    entry('峰时间 tp',ep)
    entry('半高宽',fmt(m['半高宽 / s'])+' s')
   }else{
   entry('峰电位 Ep',ep)
   entry('半峰电位 Eh',fmt(m['Eh / V'])+' V')
   if(m['半高宽 / V']!=null)entry('半高宽',fmt(m['半高宽 / V']*1000)+' mV')
   }
   entry(unit.includes('cm')?'净峰电流密度':'峰电流 ip',height)
   if(unit.includes('cm'))entry('峰电流 ip',fmt(m['ip / A']*1e6)+' µA')
   const q=m['电量 / C']
   const kind=m['峰面积类型']
   if(q==null)entry(kind+' 面积',fmt(m['面积 / (V A)'])+' V·A')
   else{
    const [scale,label]=[[1,'C'],[1e3,'mC'],[1e6,'µC'],[1e9,'nC'],[1e12,'pC']].find(([f])=>Math.abs(q)*f>=1||f===1e12)
    entry(kind+' 电量',fmt(q*scale)+' '+label)
   }
   }
   const item=el('span',m['方向']+'　'+ep+'　')
   item.append(el('b',height));quick.append(item)
  }
  if(results.length)row.querySelector('button').append(quick)
  $('notes').append(section)
 })
}
