'use strict'
// Keep non-destructive history scoped to this exact selection.
const recipes=new Map()
let recipe=null
let recipeKey=''
let copySteps=[]
const operationNames={
 smooth:'最小二乘平滑',median:'中值去尖峰',lowpass:'傅里叶低通',baseline:'拟合并扣基线',line:'两点扣基线',
 subtract:'扣除背景',mean:'信号平均',interpolate:'傅里叶插值',resample:'等间距重采样',segment:'提取扫描段',
 snip:'去除首尾点',replace:'修改单点',offset:'纵轴平移',multiply:'纵轴倍率',reverse:'电流反号'
}
function newRecipe(steps=[]){return {steps,undo:[],redo:[],original:false}}
function assignRecipe(ids,steps){recipes.set(ids.join(','),newRecipe(steps||[]))}
function syncRecipe(ids){
 if(!files.length)recipes.clear()
 recipeKey=ids.join(',')
 if(!recipes.has(recipeKey))assignRecipe(ids,[])
 recipe=recipes.get(recipeKey)
 renderRecipe()
}
function activeSteps(){return recipe&&!recipe.original?recipe.steps:[]}
function commitRecipe(changed){
 recipe.undo.push(recipe.steps)
 if(recipe.undo.length>50)recipe.undo.shift()
 recipe.steps=changed;recipe.original=false;recipe.redo=[]
 renderRecipe()
 schedule(0)
}
function undoRecipe(reverse=false){
 if(!recipe||playing)return
 const source=reverse?recipe.redo:recipe.undo,target=reverse?recipe.undo:recipe.redo
 if(!source.length)return
 target.push(recipe.steps);recipe.steps=source.pop()
 recipe.original=false;renderRecipe();schedule(0)
}
function renderRecipe(){
 const bar=$('recipeBar')
 bar.hidden=!recipeKey||(!recipe.steps.length&&!recipe.undo.length&&!recipe.redo.length)
 text('editSignal','数据处理'+(recipe.steps.length?' · '+recipe.steps.length:''))
 $('editSignal').disabled=!recipeKey
 text('bypass',recipe.original?'返回处理结果':'对照原始信号')
 $('bypass').disabled=!recipe.steps.length
 $('bypass').classList.toggle('selected',recipe.original)
 $('undoStep').disabled=!recipe.undo.length;$('redoStep').disabled=!recipe.redo.length
 const info=recipe.steps.map(p=>operationNames[p.op]).join(' → ')
 text('sequenceName',recipe.original?'当前显示处理前数据':info||'已还原')
 $('sequenceName').title=info
}
function operationSummary(p){
 const {op,...args}=p
 return operationNames[op]+'　'+Object.values(args).join(' · ')
}
function signalEditor(initial='smooth'){
 const panel=el('div','')
 panel.className='signalEditor'
 const bench=el('div',''),journal=el('div','')
 panel.append(bench,journal)
 const kind=activeKind
 const unit=({E:'A',t:'A',index:'A',V:'V',U:'V',C:'C',Q:'Hz',ZE:'Ω',ZT:'Ω'})[kind]
 const xunit=kind==='E'||kind==='ZE'?'V vs RHE':kind==='index'?'序号':'s'
 const allowed=Object.entries(operationNames).filter(([k])=>{
  if(kind==='Z')return ['snip','subtract','mean'].includes(k)
  if(k==='segment')return kind==='E'
  if(k==='reverse')return ['E','t','index'].includes(kind)
  return true
 })
 const menu=select(allowed)
 menu.id='operation'
 if(allowed.some(([k])=>k===initial))menu.value=initial
 const args=el('div',''),desc=el('p','')
 const apply=btn('应用到曲线',async()=>{
  const change={op:menu.value}
  for(const field of args.querySelectorAll('[name]'))change[field.name]=field.value
  const steps=[...recipe.steps,change]
  const req=payload()
  req.o.recipe=steps
  await api('checkRecipe',req)
  commitRecipe(steps)
  $('box').close()
 })
 apply.className='primary'
 bench.append(el('h2','添加处理'),menu,args,desc,apply)
 function input(name,label,value,options){
  const node=options?select(options):el('input','')
  node.name=name;node.id='op_'+name
  node.value=value
  const wrap=line(label,node)
  wrap.firstChild.htmlFor=node.id
  args.append(wrap)
 }
 menu.onchange=()=>{
  args.replaceChildren()
  text('feedback','')
  const op=menu.value
  desc.textContent={
   smooth:'按采集顺序分段，采用二次局部拟合。窗口越大，窄峰受影响越大。',
   median:'只替换处理副本中的数值。窗口点数必须为奇数。',
   lowpass:'线性扫描使用记录的扫速换算采样时间，其他曲线需要真实时间轴。',
   baseline:'用峰区以外的数据拟合。多段扫描逐段处理，多个区间用逗号分隔。',
   line:'通过两个指定横坐标处的信号做直线，扣除整段基线。按 iR 修正前坐标填写。',
   subtract:'选择一条空白曲线，取其余每条曲线减空白。方法、横坐标和扫速必须一致。',
   mean:'等权逐点平均。不同扫速、网格或方法不合并。',
   interpolate:'在原始首尾点间加密。插值不会产生新的测量信息。',
   resample:'在每段首尾之间进行线性插值，不向外延伸。',
   segment:'按采集顺序编号，换向点属于下一段。',
   snip:'输入从两端去除的点数，原文件不变。',
   replace:'请只选择一条曲线。按当前处理结果的序号和原始单位录入，修改记录随结果导出。',
   offset:'按原始纵轴单位加上常量，先于面积归一化。',
   multiply:'所有选中曲线乘相同倍数，保持原始单位。',
   reverse:'切换正负电流约定，不更改原文件。'
  }[op]
  if(op==='smooth'||op==='median')input('points','窗口点数',op==='smooth'?9:5)
  if(op==='lowpass')input('cutoff','截止频率 / Hz',1)
  if(op==='baseline'){input('ignore','排除峰区 / '+xunit,'');input('degree','多项式阶数',2)}
  if(op==='line'){input('left','起点 / '+xunit,$('fromX').value);input('right','终点 / '+xunit,$('toX').value)}
  if(op==='subtract'){
   const names=checked().map((i,j)=>[String(j+1),(j+1)+' · '+files[i][0]])
   input('blank','空白曲线',names.length,names)
  }
  if(op==='interpolate')input('scale','加密倍率',2,[2,4,8,16,32,64].map(v=>[String(v),'× '+v]))
  if(op==='resample')input('count','每段点数',500)
  if(['segment','replace'].includes(op))input('index',op==='replace'?'点序号':'扫描段',1)
  if(op==='snip'){input('start','首端点数',0);input('end','末端点数',0)}
  if(['replace','offset','multiply'].includes(op))input('value',op==='multiply'?'倍率':'数值 / '+unit,op==='multiply'?1:'')
 }
 menu.onchange()
 journal.append(el('h2','处理顺序'))
 if(!recipe.steps.length)journal.append(el('p','尚未添加步骤。处理将随回放更新，保存分析时一同归档。'))
 recipe.steps.forEach((step,i)=>{
  const r=el('div','')
  r.append(el('span',(i+1)+'　'+operationSummary(step)))
  if(i)r.append(btn('上移',()=>{const a=recipe.steps.slice();a.splice(i,1);a.splice(i-1,0,step);commitRecipe(a);signalEditor()}))
  r.append(btn('移除',()=>{commitRecipe(recipe.steps.filter((_,j)=>j!==i));signalEditor()}))
  journal.append(r)
 })
 if(recipe.steps.length){
  journal.append(btn('复制全部步骤',()=>{copySteps=structuredClone(recipe.steps);text('feedback','已复制，可在其他曲线中套用')}))
  journal.append(btn('清除步骤',()=>{commitRecipe([]);$('box').close()}))
 }
 if(copySteps.length)journal.append(btn('套用已复制步骤',async()=>{
  const req=payload();req.o.recipe=copySteps
  await api('checkRecipe',req);commitRecipe(structuredClone(copySteps));$('box').close()
 }))
 dialog('数据处理 · '+checked().length+' 条输入',[panel])
}
function configureTransform(){
 const show=$('mode').value==='transform'
 $('transformOptions').hidden=!show
 const kind=$('transform').value
 $('derivParams').hidden=kind!=='derivative'
 $('orientWrap').hidden=!['derivative','integral'].includes(kind)
 $('fftParams').hidden=kind!=='fft'
 $('mathParams').hidden=kind!=='math'
 $('mathValueWrap').hidden=!['add','subtract','multiply','divide'].includes($('mathOp').value)
 $('transformHelp').textContent={
   derivative:'局部多项式求导。用采集方向时，步长取绝对值。',
   integral:'梯形积分，分段从零开始。电位积分单位是电流乘伏特，时间积分才给出电量。',
   semiderivative:'先用七点窗口求导，再计算因果半积分。各扫描段独立计算。',
   semiintegral:'按离散半积分权重从每段起点累加。',
   fft:'非负频率，除以补零后的总长度。未做单边幅值加倍，保留直流项。',
   math:'对当前显示单位的数值做运算。面积和参比换算先于本操作。'
 }[kind]
}
function setupEditor(){
 bind('editSignal',signalEditor)
 bind('bypass',()=>{recipe.original=!recipe.original;renderRecipe();schedule(0)})
 bind('undoStep',()=>undoRecipe())
 bind('redoStep',()=>undoRecipe(true))
 $('transformOptions').oninput=configureTransform
 document.addEventListener('keydown',e=>{
  if(view!=='curve'||!e.ctrlKey||playing||$('box').open||e.target.matches('input,textarea,select'))return
  if(['z','y'].includes(e.key.toLowerCase())){e.preventDefault();undoRecipe(e.key.toLowerCase()==='y'||e.shiftKey)}
 })
}
