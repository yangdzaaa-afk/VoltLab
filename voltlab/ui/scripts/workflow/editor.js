'use strict'
// Keep non-destructive history scoped to this exact selection.
const recipes = new Map()
let recipe = null
let recipeKey = ''
let recipeEpoch = 0
let copySteps = []
const operationNames = {
  smooth: '最小二乘平滑',
  median: '中值去尖峰',
  lowpass: '傅里叶低通',
  baseline: '拟合并扣基线',
  line: '两点扣基线 · 整段',
  drawLine: '画线校正 · 局部或归零',
  subtract: '扣除背景',
  mean: '信号平均',
  interpolate: '傅里叶插值',
  resample: '等间距重采样',
  segment: '提取扫描段',
  snip: '去除首尾点',
  replace: '修改单点',
  offset: '纵轴平移',
  multiply: '纵轴倍率',
  reverse: '电流反号',
}
function newRecipe(steps = []) {
  return { steps: structuredClone(steps), undo: [], redo: [], original: false }
}
function assignRecipe(ids, steps) {
  recipes.set(ids.join(','), newRecipe(steps || []))
}
function syncRecipe(ids) {
  if (!files.length) recipes.clear()
  const key = ids.join(',')
  if (!recipes.has(key)) assignRecipe(ids, [])
  const next = recipes.get(key)
  if (key !== recipeKey || next !== recipe) ++recipeEpoch
  recipeKey = key
  recipe = next
  renderRecipe()
}
function activeSteps() {
  return recipe && !recipe.original ? recipe.steps : []
}
function commitRecipe(changed) {
  recipe.undo.push(recipe.steps)
  if (recipe.undo.length > 50) recipe.undo.shift()
  recipe.steps = structuredClone(changed)
  ++recipeEpoch
  recipe.original = false
  recipe.redo = []
  renderRecipe()
  schedule(0)
}
function undoRecipe(reverse = false) {
  if (!recipe) return
  const source = reverse ? recipe.redo : recipe.undo,
    target = reverse ? recipe.undo : recipe.redo
  if (!source.length) return
  target.push(recipe.steps)
  recipe.steps = source.pop()
  ++recipeEpoch
  recipe.original = false
  renderRecipe()
  schedule(0)
}
function renderRecipe() {
  const bar = $('recipeBar')
  bar.hidden = !recipeKey || (!recipe.steps.length && !recipe.undo.length && !recipe.redo.length)
  text('editSignal', '数据处理' + (recipe.steps.length ? ' · ' + recipe.steps.length : ''))
  $('editSignal').disabled = !recipeKey
  text('bypass', recipe.original ? '返回处理结果' : '对照原始信号')
  $('bypass').disabled = !recipe.steps.length
  $('bypass').classList.toggle('selected', recipe.original)
  $('undoStep').disabled = !recipe.undo.length
  $('redoStep').disabled = !recipe.redo.length
  if ($('resetRecipe')) $('resetRecipe').disabled = !recipe.steps.length
  const info = recipe.steps.map((p) => operationNames[p.op]).join(' → ')
  text('sequenceName', recipe.original ? '当前显示处理前数据' : info || '已还原')
  $('sequenceName').title = info
}
// The bridge is asynchronous: a directory monitor can change the selected
// curves while a dialog is open. Never commit a validated step to a different
// recipe, nor close a newer dialog when a stale response arrives.
function recipeContext(panel) {
  return { panel, key: recipeKey, target: recipe, epoch: recipeEpoch }
}
function recipeDialogAlive(context) {
  return context.panel.isConnected && $('box').open
}
function recipeCurrent(context) {
  return (
    recipeDialogAlive(context) &&
    view === 'curve' &&
    context.key === recipeKey &&
    context.target === recipe &&
    context.epoch === recipeEpoch &&
    checked().join(',') === context.key
  )
}
function recipeStale(context) {
  if (recipeDialogAlive(context))
    text('feedback', '曲线或分析条件已变化，本次未应用。请关闭后重新打开数据处理。')
  return false
}
function recipeSignature(request) {
  const o = request.o
  return JSON.stringify([
    request.ids,
    o.basis,
    o.ref,
    o.area,
    o.limit,
    o.scan,
    o.currentSign,
    o.conditionMode,
    o.paper?.unit,
    o.paper?.voltageUnit,
    o.paper?.chargeUnit,
  ])
}
async function validateRecipeChange(context, changed) {
  if (context.panel.inert) return false
  if (!recipeCurrent(context)) return recipeStale(context)
  const req = payload()
  if (req.ids.join(',') !== context.key) return recipeStale(context)
  const signature = recipeSignature(req)
  req.o.recipe = structuredClone(changed)
  context.panel.inert = true
  try {
    await api('checkRecipe', req)
    if (!recipeCurrent(context) || signature !== recipeSignature(payload())) return recipeStale(context)
    commitRecipe(req.o.recipe)
    return true
  } catch (e) {
    // A stale rejection belongs to the closed/old dialog only.
    if (recipeCurrent(context) && signature === recipeSignature(payload())) throw e
    return recipeStale(context)
  } finally {
    if (context.panel.isConnected) context.panel.inert = false
  }
}
function resetRecipe() {
  if (recipe?.steps.length) commitRecipe([])
}
function operationSummary(p) {
  const { op, ...args } = p
  if (op === 'replace' && 'before' in p)
    return (
      '第 ' +
      p.segment +
      ' 段 · 第 ' +
      p.index +
      ' 点　' +
      Number(p.before).toPrecision(5) +
      ' → ' +
      Number(p.value).toPrecision(5) +
      ' ' +
      p.unit +
      (p.note ? ' · ' + p.note : '')
    )
  if (op === 'snip') return '去除首端 ' + (p.start || 0) + ' 点、末端 ' + (p.end || 0) + ' 点'
  if (['line', 'drawLine', 'baseline'].includes(op)) {
    const mode = {
      orthogonal: '正交最小二乘',
      grouped: '分组最小二乘',
      stable: '全点拟合',
      chi: '按拖动方向',
      constant: '水平归零',
      local: '仅选区',
    }
    const where = +p.segment ? '第 ' + p.segment + ' 段' : '全部段'
    const method =
      op === 'baseline'
        ? mode[p.algorithm || 'stable'] + ' · ' + p.degree + ' 阶'
        : op === 'line'
          ? '两点整段扣除'
          : mode[p.scope]
    const scope = op === 'baseline' ? p.ignore : p.left + ' → ' + p.right
    return [where, method, scope, p.output === 'baseline' ? '仅基线' : '扣除'].join(' · ')
  }
  return operationNames[op] + '　' + Object.values(args).join(' · ')
}
function signalEditor(initial = 'smooth') {
  if (!recipeKey) throw Error('请先选中要处理的曲线')
  if (recipe.original) throw Error('正在对照原始值。请先返回处理结果，或点击还原原始值后重新处理。')
  const panel = el('div', '')
  panel.className = 'signalEditor'
  const context = recipeContext(panel)
  const current = () => recipeCurrent(context)
  const bench = el('div', ''),
    journal = el('div', '')
  panel.append(bench, journal)
  const kind = activeKind
  const unit = { E: 'A', t: 'A', index: 'A', V: 'V', U: 'V', C: 'C', Q: 'Hz', ZE: 'Ω', ZT: 'Ω' }[kind]
  const xunit =
    kind === 'E' || kind === 'ZE'
      ? $('options').elements.basis.value === 'original'
        ? 'V（原始参比）'
        : 'V vs RHE'
      : kind === 'index'
        ? '序号'
        : 's'
  const allowed = Object.entries(operationNames).filter(([k]) => {
    if (kind === 'Z') return ['snip', 'subtract', 'mean'].includes(k)
    if (k === 'segment') return kind === 'E'
    if (k === 'reverse') return ['E', 't', 'index'].includes(kind)
    return true
  })
  const menu = select(allowed)
  menu.id = 'operation'
  if (allowed.some(([k]) => k === initial)) menu.value = initial
  const args = el('div', ''),
    desc = el('p', '')
  function getStep() {
    const change = { op: menu.value }
    for (const field of args.querySelectorAll('[name]')) change[field.name] = field.value
    return change
  }
  const apply = btn('应用到曲线', async () => {
    if (!current()) return recipeStale(context)
    const change = getStep()
    preview.stamp(change)
    points.stamp(change)
    const steps = [...context.target.steps, change]
    if ((await validateRecipeChange(context, steps)) && recipeDialogAlive(context)) $('box').close()
  })
  apply.className = 'primary'
  bench.append(el('h2', '添加处理'), menu, args, desc, apply)
  const preview = baselineBench(panel, journal, menu, args, apply, getStep, current)
  const points = pointBench(panel, journal, menu, args, apply, current)
  function input(name, label, value, options) {
    const node = options ? select(options) : el('input', '')
    node.name = name
    node.id = 'op_' + name
    node.value = value
    const wrap = line(label, node)
    wrap.firstChild.htmlFor = node.id
    args.append(wrap)
  }
  menu.onchange = () => {
    args.replaceChildren()
    text('feedback', '')
    const op = menu.value
    desc.textContent = {
      smooth: '按采集顺序分段，采用二次局部拟合。窗口越大，窄峰受影响越大。',
      median: '只替换处理副本中的数值。窗口点数必须为奇数。',
      lowpass: '线性扫描使用记录的扫速换算采样时间，其他曲线需要真实时间轴。',
      baseline: '全点拟合排除区间及端点。两种 CHI 拟合保留端点，最多排除五处峰区。保存时固定在采集坐标。',
      drawLine:
        '仅选区扣除线段本身。CHI 斜线只扣高度变化，终点之后沿拖动方向维持该扣除量。水平线归零作用于整段。',
      line: '通过两个指定横坐标处的信号做直线，扣除整段基线。按 iR 修正前坐标填写。',
      subtract: '选择一条空白曲线，取其余每条曲线减空白。方法、横坐标和扫速必须一致。',
      mean: '等权逐点平均。不同扫速、网格或方法不合并。',
      interpolate: '在原始首尾点间加密。插值不会产生新的测量信息。',
      resample: '在每段首尾之间进行线性插值，不向外延伸。',
      segment: '按采集顺序编号，换向点属于下一段。',
      snip: '在图中点选要保留的首点或末点，或直接输入去除点数。多条曲线按相同点数裁剪。',
      replace: '上下拖动采样点，或按右图单位输入新值。修改随步骤保存，原始数据不变。',
      offset: '按原始纵轴单位加上常量，先于面积归一化。',
      multiply: '所有选中曲线乘相同倍数，保持原始单位。',
      reverse: '切换正负电流约定，不更改原文件。',
    }[op]
    if (op === 'smooth' || op === 'median') input('points', '窗口点数', op === 'smooth' ? 9 : 5)
    if (op === 'lowpass') input('cutoff', '截止频率 / Hz', 1)
    if (['baseline', 'line', 'drawLine'].includes(op)) {
      input('segment', '作用范围', op === 'drawLine' ? '1' : '0', [
        ['0', '全部段 · 逐段'],
        ['1', '第 1 段'],
      ])
      input('output', '应用结果', 'difference', [
        ['difference', '扣除后曲线'],
        ['baseline', '仅保留基线'],
      ])
    }
    if (op === 'baseline') {
      input('algorithm', '算法', 'stable', [
        ['stable', '全点拟合 · 稳定'],
        ['orthogonal', 'CHI · 正交最小二乘'],
        ['grouped', 'CHI · 分组最小二乘'],
      ])
      input('degree', '多项式阶数', 2)
      input('ignore', '排除峰区 / ' + xunit, '')
      args.querySelector('[name=ignore]').placeholder = '在右图拖选，或填 起点:终点'
    }
    if (op === 'drawLine') {
      input('scope', '扣除方式', 'local', [
        ['local', '仅选区'],
        ['chi', 'CHI · 按拖动方向'],
        ['constant', '水平归零 · 整段'],
      ])
      for (const [x, y, t] of [
        ['left', 'startY', '起点'],
        ['right', 'endY', '终点'],
      ]) {
        input(x, t + ' / ' + xunit, '')
        input(y, t + ' / ' + unit, '')
      }
    }
    if (op === 'line') {
      input('left', '起点 / ' + xunit, $('fromX').value)
      input('right', '终点 / ' + xunit, $('toX').value)
    }
    if (op === 'subtract') {
      const names = checked().map((i, j) => [String(j + 1), j + 1 + ' · ' + files[i][0]])
      input('blank', '空白曲线', names.length, names)
    }
    if (op === 'interpolate')
      input(
        'scale',
        '加密倍率',
        2,
        [2, 4, 8, 16, 32, 64].map((v) => [String(v), '× ' + v]),
      )
    if (op === 'resample') input('count', '每段点数', 500)
    if (['segment', 'replace'].includes(op)) input('index', op === 'replace' ? '点序号' : '扫描段', 1)
    if (op === 'snip') {
      input('start', '首端点数', 0)
      input('end', '末端点数', 0)
      input('rule', '允许范围', 'chi', [
        ['chi', '按 CHI 限制'],
        ['custom', '至少留两点'],
      ])
    }
    if (['replace', 'offset', 'multiply'].includes(op))
      input('value', op === 'multiply' ? '倍率' : '数值 / ' + unit, op === 'multiply' ? 1 : '')
    if (op === 'replace') input('note', '修改说明（选填）', '')
    preview.update()
    points.update()
  }
  menu.onchange()
  journal.append(el('h2', '处理顺序'))
  if (!recipe.steps.length)
    journal.append(el('p', '尚未添加步骤。处理结果随数据更新，保存分析时一同归档。'))
  recipe.steps.forEach((step, i) => {
    const r = el('div', '')
    r.append(el('span', i + 1 + '　' + operationSummary(step)))
    if (i)
      r.append(
        btn('上移', async () => {
          if (!current()) return recipeStale(context)
          const a = context.target.steps.slice()
          a.splice(i, 1)
          a.splice(i - 1, 0, step)
          if ((await validateRecipeChange(context, a)) && recipeDialogAlive(context)) signalEditor()
        }),
      )
    r.append(
      btn('移除', async () => {
        if (!current()) return recipeStale(context)
        const a = context.target.steps.filter((_, j) => j !== i)
        if (!a.length) {
          resetRecipe()
          signalEditor()
        } else if ((await validateRecipeChange(context, a)) && recipeDialogAlive(context)) signalEditor()
      }),
    )
    journal.append(r)
  })
  if (recipe.steps.length) {
    journal.append(
      btn('复制全部步骤', () => {
        if (!current()) return recipeStale(context)
        copySteps = structuredClone(context.target.steps)
        text('feedback', '已复制，可在其他曲线中套用')
      }),
    )
    journal.append(
      btn('清除步骤', () => {
        if (!current()) return recipeStale(context)
        resetRecipe()
        $('box').close()
      }),
    )
  }
  if (copySteps.length)
    journal.append(
      btn('套用已复制步骤', async () => {
        if (!current()) return recipeStale(context)
        const steps = structuredClone(copySteps)
        if ((await validateRecipeChange(context, steps)) && recipeDialogAlive(context)) $('box').close()
      }),
    )
  dialog('数据处理 · ' + checked().length + ' 条输入', [panel])
}
function configureTransform() {
  const show = $('mode').value === 'transform'
  $('transformOptions').hidden = !show
  const kind = $('transform').value
  $('derivParams').hidden = kind !== 'derivative'
  $('orientWrap').hidden = !['derivative', 'integral'].includes(kind)
  $('fftParams').hidden = kind !== 'fft'
  $('mathParams').hidden = kind !== 'math'
  $('mathValueWrap').hidden = !['add', 'subtract', 'multiply', 'divide'].includes($('mathOp').value)
  $('transformHelp').textContent = {
    derivative: '局部多项式求导。用采集方向时，步长取绝对值。',
    integral: '梯形积分，分段从零开始。电位积分单位是电流乘伏特，时间积分才给出电量。',
    semiderivative: '先用七点窗口求导，再计算因果半积分。各扫描段独立计算。',
    semiintegral: '按离散半积分权重从每段起点累加。',
    fft: '非负频率，除以补零后的总长度。未做单边幅值加倍，保留直流项。',
    math: '对当前显示单位的数值做运算。面积和参比换算先于本操作。',
  }[kind]
}
function setupEditor() {
  bind('editSignal', signalEditor)
  bind('bypass', () => {
    if (!recipe?.steps.length) return
    recipe.original = !recipe.original
    ++recipeEpoch
    renderRecipe()
    schedule(0)
  })
  const reset = btn('还原原始值', resetRecipe)
  reset.id = 'resetRecipe'
  reset.title = '清除本组选中曲线的处理步骤，不改原始数据；可撤销和重做'
  reset.disabled = true
  $('bypass').insertAdjacentElement('afterend', reset)
  bind('undoStep', () => undoRecipe())
  bind('redoStep', () => undoRecipe(true))
  $('transformOptions').oninput = configureTransform
  document.addEventListener('keydown', (e) => {
    if (
      view !== 'curve' ||
      !e.ctrlKey ||
      document.querySelector('dialog[open]') ||
      e.target.matches('input,textarea,select')
    )
      return
    if (['z', 'y'].includes(e.key.toLowerCase())) {
      e.preventDefault()
      undoRecipe(e.key.toLowerCase() === 'y' || e.shiftKey)
    }
  })
}
