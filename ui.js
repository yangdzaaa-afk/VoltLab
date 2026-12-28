const $=id=>document.getElementById(id)
const message=s=>$('status').textContent=s
const fields=id=>Object.fromEntries(new FormData($(id)))
const show=(cls,value)=>document.querySelectorAll('.'+cls).forEach(el=>el.hidden=!value)
function bind(id,fn){$(id).onclick=async e=>{e.preventDefault();await fn()}}
async function api(cmd,p=null){
  document.body.classList.add('busy')
  message('正在处理…')
  try{
    const res=await window.pywebview.api.call(cmd,p)
    if(!res.ok)throw Error(res.error)
    message('已完成')
    return res.value
  }catch(e){message('未完成　'+e.message);throw e}
  finally{document.body.classList.remove('busy')}
}
function tab(data){
  $('planner').hidden=data
  $('data').hidden=!data
  $('goPlan').classList.toggle('active',!data)
  $('goData').classList.toggle('active',data)
}
bind('goPlan',()=>tab(false))
bind('goData',()=>tab(true))
bind('ports',async()=>{
  $('portReport').textContent=await api('ports')
  $('portBox').showModal()
})
let queue=[],edit=-1
function method(){
  show('cv',$('tech').value==='cv')
  show('lsv',$('tech').value==='lsv')
}
$('tech').onchange=method
method()
function fill(row,index){
  for(const el of $('form').elements)if(el.name)el.value=row[el.name]??el.defaultValue
  edit=index
  $('enqueue').textContent=edit<0?'加入队列':'保存第 '+(index+1)+' 项'
  method()
}
function nextName(){
  let n=queue.length+1
  const name=()=>$('tech').value.toUpperCase()+'_'+String(n).padStart(2,'0')
  while(queue.some(r=>r.name.toUpperCase()===name()))n++
  return name()
}
async function refresh(rows){
  const text=rows.length?await api('plan',rows):'等待加入实验'
  queue=rows
  $('count').textContent=rows.length
  $('macro').textContent=text
  $('empty').hidden=!!rows.length
  $('queue').replaceChildren()
  fill({...fields('form'),name:nextName()},-1)
  rows.forEach((r,i)=>{
    const box=document.createElement('article')
    const title=document.createElement('b')
    title.textContent=(i+1)+'　'+r.name+'　·　'+r.tech.toUpperCase()
    const line=document.createElement('p')
    line.textContent=(r.tech==='cv'?r.el+' 至 '+r.eh+' V　'+r.cl+' 段':r.ei+' → '+r.ef+' V')+'　'+r.v+' mV/s'
    box.append(title,line)
    function action(label,fn){
      const btn=document.createElement('button')
      btn.textContent=label;btn.onclick=fn;box.append(btn,' ')
    }
    action('编辑',()=>fill(r,i))
    action('复制',()=>fill({...r,name:nextName()},-1))
    if(i)action('上移',()=>{let a=rows.slice();a.splice(i,1);a.splice(i-1,0,r);refresh(a)})
    action('移除',()=>refresh(rows.filter((_,j)=>j!==i)))
    $('queue').append(box)
  })
}
$('form').onsubmit=e=>{
  e.preventDefault()
  const rows=queue.slice()
  rows[edit<0?rows.length:edit]=fields('form')
  refresh(rows)
}
bind('load',async()=>{
  if(queue.length&&!confirm('读取模板将替换当前队列，继续？'))return
  const rows=await api('load')
  if(rows)await refresh(rows)
})
for(const id of ['json','params','batch'])bind(id,async()=>{
  if(id==='params'&&queue.length!==1)return message('参数宏仅支持单个实验')
  if(id==='batch'&&!confirm('宏包含 run。请在原厂软件核验后再执行。现在只保存文件，继续？'))return
  message(await api(id,queue))
})
function reset(){
  $('plot').removeAttribute('src')
  $('blank').hidden=false
  $('notes').textContent=$('legend').textContent=''
}
function payload(){
  return {ids:[...document.querySelectorAll('#files input:checked')].map(el=>+el.value),o:fields('options')}
}
async function preview(){
  reset()
  const p=payload()
  if(!p.ids.length)return message('请勾选数据')
  const [img,notes,names]=await api('preview',p)
  if(JSON.stringify(p)!==JSON.stringify(payload()))return
  $('blank').hidden=true
  $('plot').src='data:image/svg+xml;base64,'+img
  $('notes').textContent=notes.join('\n')
  $('legend').textContent=names.map((s,i)=>(i+1)+' · '+s).join('　')
}
$('options').oninput=()=>{reset();show('cap',$('mode').value==='cap');show('tafel',$('mode').value==='tafel')}
$('options').oninput()
$('options').onsubmit=e=>{e.preventDefault();preview()}
bind('open',async()=>{
  const [files,errors]=await api('open')
  $('errors').textContent=errors.join('\n')
  const old=payload().ids
  const size=$('files').childElementCount
  $('files').replaceChildren()
  files.forEach(([name,k,n],i)=>{
    const el=document.createElement('label')
    const cb=document.createElement('input')
    cb.type='checkbox';cb.value=i;cb.checked=i<size?old.includes(i):k===files[old[0]??size][1]
    cb.onchange=preview
    const sub=document.createElement('small')
    sub.textContent=({E:'电位',t:'时间',Z:'阻抗',Q:'频移'})[k]+'　'+n+' 点'
    el.append(cb,' '+name,sub)
    $('files').append(el)
  })
  if(files.length)await preview()
})
bind('clear',async()=>{
  await api('clear')
  $('files').replaceChildren()
  $('errors').textContent=''
  reset()
})
for(const id of ['xlsx','png','pdf'])bind(id,async()=>{
  if(!$('plot').hasAttribute('src'))return message('请先更新分析')
  message(await api(id,payload()))
})
