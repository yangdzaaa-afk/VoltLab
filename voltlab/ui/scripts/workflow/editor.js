'use strict'

const editorText = (zh, en) =>
  typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)
// Keep non-destructive history scoped to this exact selection.
const recipes = new Map()
let recipe = null
let recipeKey = ''
let recipeEpoch = 0
let copySteps = []
const operationNames = () => ({
  smooth: editorText('最小二乘平滑', 'Least-squares smoothing'),
  median: editorText('中值去尖峰', 'Median spike removal'),
  lowpass: editorText('傅里叶低通', 'Fourier low-pass filter'),
  baseline: editorText('拟合并扣基线', 'Fit and subtract baseline'),
  line: editorText('两点扣基线 · 整段', 'Two-point baseline · full segment'),
  drawLine: editorText('画线校正 · 局部或归零', 'Line correction · local or zeroing'),
  subtract: editorText('扣除背景', 'Subtract background'),
  mean: editorText('信号平均', 'Signal averaging'),
  interpolate: editorText('傅里叶插值', 'Fourier interpolation'),
  resample: editorText('等间距重采样', 'Uniform resampling'),
  segment: editorText('提取扫描段', 'Extract sweep segment'),
  snip: editorText('去除首尾点', 'Trim endpoint samples'),
  replace: editorText('修改单点', 'Edit one sample'),
  offset: editorText('纵轴平移', 'Y offset'),
  multiply: editorText('纵轴倍率', 'Y scale factor'),
  reverse: editorText('电流反号', 'Reverse current sign'),
})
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
  text('editSignal', editorText('数据处理', 'Data processing') + (recipe.steps.length ? ' · ' + recipe.steps.length : ''))
  $('editSignal').disabled = !recipeKey
  text('bypass', recipe.original ? editorText('返回处理结果', 'Return to processed data') : editorText('对照原始信号', 'Compare raw signal'))
  $('bypass').disabled = !recipe.steps.length
  $('bypass').classList.toggle('selected', recipe.original)
  $('undoStep').disabled = !recipe.undo.length
  $('redoStep').disabled = !recipe.redo.length
  if ($('resetRecipe')) $('resetRecipe').disabled = !recipe.steps.length
  const info = recipe.steps.map((p) => operationNames()[p.op]).join(' → ')
  text('sequenceName', recipe.original ? editorText('当前显示处理前数据', 'Showing unprocessed data') : info || editorText('已还原', 'Restored'))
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
    text('feedback', editorText('曲线或分析条件已变化，本次未应用。请关闭后重新打开数据处理。', 'Curves or analysis conditions changed. Changes were not applied. Close and reopen data processing.'))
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
      editorText(`第 ${p.segment} 段 · 第 ${p.index} 点　`, `Segment ${p.segment} · Point ${p.index}　`) +
      Number(p.before).toPrecision(5) +
      ' → ' +
      Number(p.value).toPrecision(5) +
      ' ' +
      p.unit +
      (p.note ? ' · ' + p.note : '')
    )
  if (op === 'subtract' || op === 'mean') {
    const label = op === 'subtract' ? editorText('空白曲线 ', 'Blank curve ') + (p.blank || editorText('末条', 'last')) : ''
    const grid = p.grid === 'chi' ? editorText('原厂按序号', 'CHI index match') : editorText('相同横轴网格', 'Matching X grid')
    return [operationNames()[op], label, grid].filter(Boolean).join(' · ')
  }
  if (op === 'snip') return editorText(`去除首端 ${p.start || 0} 点、末端 ${p.end || 0} 点`, `Trim ${p.start || 0} points at start, ${p.end || 0} at end`)
  if (['line', 'drawLine', 'baseline'].includes(op)) {
    const mode = {
      orthogonal: editorText('正交最小二乘', 'Orthogonal least squares'),
      grouped: editorText('分组最小二乘', 'Grouped least squares'),
      stable: editorText('全点拟合', 'All-point fit'),
      chi: editorText('按拖动方向', 'Along drag direction'),
      constant: editorText('水平归零', 'Horizontal zeroing'),
      local: editorText('仅选区', 'Selected region only'),
    }
    const where = +p.segment ? editorText(`第 ${p.segment} 段`, `Segment ${p.segment}`) : editorText('全部段', 'All segments')
    const method =
      op === 'baseline'
        ? mode[p.algorithm || 'stable'] + ' · ' + editorText(p.degree + ' 阶', 'Order ' + p.degree)
        : op === 'line'
          ? editorText('两点整段扣除', 'Two-point full-segment subtraction')
          : mode[p.scope]
    const scope = op === 'baseline' ? p.ignore : p.left + ' → ' + p.right
    return [where, method, scope, p.output === 'baseline' ? editorText('仅基线', 'Baseline only') : editorText('扣除', 'Subtract')].join(' · ')
  }
  return operationNames()[op] + '　' + Object.values(args).join(' · ')
}
function signalEditor(initial = 'smooth') {
  if (!recipeKey) throw Error(editorText('请先选中要处理的曲线', 'Select the curves to process first'))
  if (recipe.original) throw Error(editorText('正在对照原始值。请先返回处理结果，或点击还原原始值后重新处理。', 'Viewing raw data for comparison. Return to processed data or restore raw values before processing again.'))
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
        ? editorText('V（原始参比）', 'V (original reference)')
        : 'V vs RHE'
      : kind === 'index'
        ? editorText('序号', 'Index')
        : 's'
  const allowed = Object.entries(operationNames()).filter(([k]) => {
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
  const apply = btn(editorText('应用到曲线', 'Apply to curves'), async () => {
    if (!current()) return recipeStale(context)
    const change = getStep()
    preview.stamp(change)
    points.stamp(change)
    const steps = [...context.target.steps, change]
    if ((await validateRecipeChange(context, steps)) && recipeDialogAlive(context)) $('box').close()
  })
  apply.className = 'primary'
  bench.append(el('h2', editorText('添加处理', 'Add operation')), menu, args, desc, apply)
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
      smooth: editorText('按采集顺序分段，采用二次局部拟合。窗口越大，窄峰受影响越大。', 'Segment in acquisition order and use a local quadratic fit. Larger windows affect narrow peaks more strongly.'),
      median: editorText('只替换处理副本中的数值。窗口点数必须为奇数。', 'Replace only values in the processed copy. Window length must be odd.'),
      lowpass: editorText('线性扫描使用记录的扫速换算采样时间，其他曲线需要真实时间轴。', 'Linear sweeps use the recorded scan rate to derive sampling time; other curves require actual time axes.'),
      baseline: editorText('全点拟合排除区间及端点。两种 CHI 拟合保留端点，最多排除五处峰区。保存时固定在采集坐标。', 'The all-point fit excludes specified intervals and endpoints. The two CHI fits retain endpoints and exclude at most five peak regions. Saved coordinates remain tied to acquisition.'),
      drawLine:
        editorText('仅选区扣除线段本身。CHI 斜线只扣高度变化，终点之后沿拖动方向维持该扣除量。水平线归零作用于整段。', 'Local subtraction removes the line within the region. A sloped CHI line subtracts only its height change and keeps that correction beyond the endpoint in the drag direction. Horizontal zeroing applies to the full segment.'),
      line: editorText('通过两个指定横坐标处的信号做直线，扣除整段基线。按 iR 修正前坐标填写。', 'Build a line through the signals at two specified X coordinates and subtract it from the full segment. Enter coordinates before iR correction.'),
      subtract: editorText('选择一条空白曲线，取其余每条曲线减空白。方法和扫速须一致，默认要求相同横轴网格。', 'Select a blank curve to subtract from each other curve. Methods and scan rates must match. Matching X grids are required by default.'),
      mean: editorText('等权逐点平均。方法和扫速须一致，默认要求相同横轴网格。', 'Average pointwise with equal weights. Methods and scan rates must match. Matching X grids are required by default.'),
      interpolate: editorText('在原始首尾点间加密。插值不会产生新的测量信息。', 'Interpolate between the first and last original samples. Interpolation adds no new measurement information.'),
      resample: editorText('在每段首尾之间进行线性插值，不向外延伸。', 'Linearly interpolate within each segment without extrapolation.'),
      segment: editorText('按采集顺序编号，换向点属于下一段。', 'Number in acquisition order; turning points belong to the next segment.'),
      snip: editorText('在图中点选要保留的首点或末点，或直接输入去除点数。多条曲线按相同点数裁剪。', 'Select the first or last point to keep, or enter the number to remove. Multiple curves are trimmed by the same number of points.'),
      replace: editorText('上下拖动采样点，或按右图单位输入新值。修改随步骤保存，原始数据不变。', 'Drag a sample vertically or enter a new value in the units shown at right. The edit is saved with processing steps; raw data stay unchanged.'),
      offset: editorText('按原始纵轴单位加上常量，先于面积归一化。', 'Add a constant in the original Y units before area normalization.'),
      multiply: editorText('所有选中曲线乘相同倍数，保持原始单位。', 'Multiply all selected curves by the same factor, retaining original units.'),
      reverse: editorText('切换正负电流约定，不更改原文件。', 'Switch current sign conventions without changing the source file.'),
    }[op]
    if (op === 'smooth' || op === 'median') input('points', editorText('窗口点数', 'Window points'), op === 'smooth' ? 9 : 5)
    if (op === 'lowpass') input('cutoff', editorText('截止频率 / Hz', 'Cutoff frequency / Hz'), 1)
    if (['baseline', 'line', 'drawLine'].includes(op)) {
      input('segment', editorText('作用范围', 'Scope'), op === 'drawLine' ? '1' : '0', [
        ['0', editorText('全部段 · 逐段', 'All segments · individually')],
        ['1', editorText('第 1 段', 'Segment 1')],
      ])
      input('output', editorText('应用结果', 'Output'), 'difference', [
        ['difference', editorText('扣除后曲线', 'Baseline-subtracted curve')],
        ['baseline', editorText('仅保留基线', 'Keep baseline only')],
      ])
    }
    if (op === 'baseline') {
      input('algorithm', editorText('算法', 'Algorithm'), 'stable', [
        ['stable', editorText('全点拟合 · 稳定', 'All-point fit · stable')],
        ['orthogonal', editorText('CHI · 正交最小二乘', 'CHI · orthogonal least squares')],
        ['grouped', editorText('CHI · 分组最小二乘', 'CHI · grouped least squares')],
      ])
      input('degree', editorText('多项式阶数', 'Polynomial order'), 2)
      input('ignore', editorText('排除峰区 / ', 'Exclude peak regions / ') + xunit, '')
      args.querySelector('[name=ignore]').placeholder = editorText('在右图拖选，或填 起点:终点', 'Drag on the plot or enter start:end')
    }
    if (op === 'drawLine') {
      input('scope', editorText('扣除方式', 'Subtraction method'), 'local', [
        ['local', editorText('仅选区', 'Selected region only')],
        ['chi', editorText('CHI · 按拖动方向', 'CHI · along drag direction')],
        ['constant', editorText('水平归零 · 整段', 'Horizontal zeroing · full segment')],
      ])
      for (const [x, y, t] of [
        ['left', 'startY', editorText('起点', 'Start')],
        ['right', 'endY', editorText('终点', 'End')],
      ]) {
        input(x, t + ' / ' + xunit, '')
        input(y, t + ' / ' + unit, '')
      }
    }
    if (op === 'line') {
      input('left', editorText('起点 / ', 'Start / ') + xunit, $('fromX').value)
      input('right', editorText('终点 / ', 'End / ') + xunit, $('toX').value)
    }
    if (op === 'subtract') {
      const names = checked().map((i, j) => [String(j + 1), j + 1 + ' · ' + files[i][0]])
      input('blank', editorText('空白曲线', 'Blank curve'), names.length, names)
    }
    if (['subtract', 'mean'].includes(op) && ['E', 't'].includes(kind)) {
      input('grid', editorText('横轴匹配', 'X alignment'), 'exact', [
        ['exact', editorText('相同网格', 'Matching grid')],
        ['chi', editorText('原厂按序号 · ±2 步', 'CHI index match · ±2 steps')],
      ])
      desc.textContent += editorText(' 原厂按序号时不插值，横坐标差不得超过主曲线首个步长的两倍。', ' CHI matches by index without interpolation. Each X difference may be at most twice the first step of the primary curve.')
      desc.textContent += op === 'subtract' ? editorText('结果沿用空白曲线的横坐标。', ' The result uses the blank X grid.') : editorText('结果沿用首条曲线的横坐标。', ' The result uses the first X grid.')
    }
    if (op === 'interpolate')
      input(
        'scale',
        editorText('加密倍率', 'Interpolation factor'),
        2,
        [2, 4, 8, 16, 32, 64].map((v) => [String(v), '× ' + v]),
      )
    if (op === 'resample') input('count', editorText('每段点数', 'Points per segment'), 500)
    if (['segment', 'replace'].includes(op)) input('index', op === 'replace' ? editorText('点序号', 'Point index') : editorText('扫描段', 'Sweep segment'), 1)
    if (op === 'snip') {
      input('start', editorText('首端点数', 'Points to trim at start'), 0)
      input('end', editorText('末端点数', 'Points to trim at end'), 0)
      input('rule', editorText('允许范围', 'Allowed range'), 'chi', [
        ['chi', editorText('按 CHI 限制', 'CHI limit')],
        ['custom', editorText('至少留两点', 'Keep at least two points')],
      ])
    }
    if (['replace', 'offset', 'multiply'].includes(op))
      input('value', op === 'multiply' ? editorText('倍率', 'Factor') : editorText('数值 / ', 'Value / ') + unit, op === 'multiply' ? 1 : '')
    if (op === 'replace') input('note', editorText('修改说明（选填）', 'Edit note (optional)'), '')
    preview.update()
    points.update()
  }
  menu.onchange()
  journal.append(el('h2', editorText('处理顺序', 'Processing order')))
  if (!recipe.steps.length)
    journal.append(el('p', editorText('尚未添加步骤。处理结果随数据更新，保存分析时一同归档。', 'No steps added. Processed results follow data updates and are archived when saving the analysis.')))
  recipe.steps.forEach((step, i) => {
    const r = el('div', '')
    r.append(el('span', i + 1 + '　' + operationSummary(step)))
    if (i)
      r.append(
        btn(editorText('上移', 'Move up'), async () => {
          if (!current()) return recipeStale(context)
          const a = context.target.steps.slice()
          a.splice(i, 1)
          a.splice(i - 1, 0, step)
          if ((await validateRecipeChange(context, a)) && recipeDialogAlive(context)) signalEditor()
        }),
      )
    r.append(
      btn(editorText('移除', 'Remove'), async () => {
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
      btn(editorText('复制全部步骤', 'Copy all steps'), () => {
        if (!current()) return recipeStale(context)
        copySteps = structuredClone(context.target.steps)
        text('feedback', editorText('已复制，可在其他曲线中套用', 'Copied; can be applied to other curves'))
      }),
    )
    journal.append(
      btn(editorText('清除步骤', 'Clear steps'), () => {
        if (!current()) return recipeStale(context)
        resetRecipe()
        $('box').close()
      }),
    )
  }
  if (copySteps.length)
    journal.append(
      btn(editorText('套用已复制步骤', 'Apply copied steps'), async () => {
        if (!current()) return recipeStale(context)
        const steps = structuredClone(copySteps)
        if ((await validateRecipeChange(context, steps)) && recipeDialogAlive(context)) $('box').close()
      }),
    )
  dialog(editorText('数据处理 · ', 'Data processing · ') + checked().length + editorText(' 条输入', checked().length === 1 ? ' input' : ' inputs'), [panel])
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
  const full = $('spectrumView')?.value
  const compat = $('mathOp').value?.startsWith('chi')
  $('transformHelp').textContent = {
    derivative: editorText('局部多项式求导。用采集方向时，步长取绝对值。', 'Local polynomial differentiation. In acquisition direction, absolute step sizes are used.'),
    integral: editorText('梯形积分，分段从零开始。电位积分单位是电流乘伏特，时间积分才给出电量。', 'Trapezoidal integration, starting each segment from zero. Potential integration has units of current × voltage; only time integration yields charge.'),
    semiderivative: editorText('先用七点窗口求导，再计算因果半积分。各扫描段独立计算。', 'Differentiate with a seven-point window, then calculate the causal semi-integral. Each sweep segment is calculated independently.'),
    semiintegral: editorText('按离散半积分权重从每段起点累加。', 'Accumulate discrete semi-integral weights from the start of each segment.'),
    fft: ['full', 'log'].includes(full)
      ? editorText('按输入列原始单位分段计算全谱，负频率排在奈奎斯特频率后。', 'Full spectrum per segment in source units. Negative frequencies follow Nyquist in CHI order.') +
        (full === 'log' ? editorText('小于 10⁻³⁸ 的值（含负数）记作 −38，非 dB。', ' Values below 10⁻³⁸, including negatives, become −38. This is not dB.') : '')
      : editorText('非负频率，除以补零后的总长度。未做单边幅值加倍，保留直流项。', 'Nonnegative frequencies, divided by padded total length. No one-sided amplitude doubling; retain DC.'),
    math: compat
      ? editorText('使用输入列单位和原厂边界值，不做面积、参比和显示倍率换算。原始数据保留。', 'Use source units and CHI boundary values, before area, reference and display scaling. Source data are preserved.')
      : editorText('对当前显示单位的数值做运算。面积和参比换算先于本操作。', 'Operate on values in current display units, after area and reference conversion.'),
  }[kind]
}
// Called by uiLanguage.apply() on language changes. This refreshes presentation
// only: neither the analysis recipe nor its revision/undo history is modified.
function refreshAnalysisLanguage() {
  if (recipe) renderRecipe()
  const reset = $('resetRecipe')
  if (reset) {
    reset.textContent = editorText('还原原始值', 'Restore raw values')
    reset.title = editorText('清除本组选中曲线的处理步骤，不改原始数据；可撤销和重做',
      'Clear processing steps for this selection without modifying raw data; undo and redo are available')
  }
  if ($('transform')) configureTransform()
  if (typeof appearanceUI !== 'undefined') appearanceUI.refreshLanguage?.()
  if (typeof chartNotes !== 'undefined') chartNotes.refreshLanguage?.()
  if (typeof plotNav !== 'undefined') plotNav.refreshLanguage?.()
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
  const reset = btn(editorText('还原原始值', 'Restore raw values'), resetRecipe)
  reset.id = 'resetRecipe'
  reset.title = editorText('清除本组选中曲线的处理步骤，不改原始数据；可撤销和重做', 'Clear processing steps for this selection without modifying raw data; undo and redo are available')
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
