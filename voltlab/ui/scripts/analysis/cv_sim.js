const cvSim = (() => {
  const box = $('cvBox'),
    clone = structuredClone
  const view = $('cvView'),
    source = $('cvData')
  let cfg,
    active,
    lastResult,
    stats,
    loaded = false,
    offset = 0,
    screen = 'model'
  let working = false,
    stopping = false,
    picture = 0,
    animation = 0,
    runSerial = 0
  let pending = null
  const fmt = (x, n = 6) => (x == null ? '—' : String(Number(Number(x).toPrecision(n))))
  const amp = (x) => {
    const [factor, unit] = [
      [1, 'A'],
      [1e3, 'mA'],
      [1e6, 'µA'],
      [1e9, 'nA'],
      [1e12, 'pA'],
    ].find(([m]) => Math.abs(x * m) >= 1 || m === 1e12)
    return fmt(x * factor, 5) + ' ' + unit
  }
  const shift = () => ($('cvScale').value === 'rhe' ? offset : 0)
  const display = (x, voltage = false) =>
    x == null || x === '' ? '' : fmt(+x + (voltage ? shift() : 0), voltage ? 6 : 7)
  const read = (x, voltage = false) =>
    x == null || String(x).trim() === ''
      ? ''
      : Number.isFinite(+x)
        ? +(+x - (voltage ? shift() : 0)).toPrecision(13)
        : x
  const ids = () =>
    source.value === 'none' ? [] : source.value === 'selected' ? checked() : [+source.value]
  const message = (s, bad = false) => {
    text('cvStatus', s)
    $('cvStatus').classList.toggle('error', bad)
  }
  const fail = (e) => message(e.message || String(e), true)
  const run = (fn) => Promise.resolve().then(fn).catch(fail)
  const on = (key, fn) =>
    ($('cv' + key).onclick = (e) => {
      e.preventDefault()
      run(fn)
    })
  const button = (label, fn) => {
    const b = el('button', label)
    b.type = 'button'
    b.onclick = () => run(fn)
    return b
  }
  function changed() {
    stopAnimation()
    stats = null
    lastResult = null
    picture++
    $('cvUse').disabled = $('cvExcel').disabled = $('cvPdf').disabled = $('cvSvg').disabled = true
    $('cvEqList').hidden = true
    $('cvTime').hidden = true
    $('cvImage').hidden = true
    $('cvEmpty').hidden = false
    text('cvEmpty', '参数已更改，计算后显示曲线')
    text('cvInfo', '')
    message('修改完成后点“计算”或按 Ctrl + Enter')
  }
  function field(obj, k, v = false, placeholder = '') {
    const input = el('input', '')
    input.value = display(obj[k], v)
    if (input.value) input.title = String(+obj[k] + (v ? shift() : 0))
    input.placeholder = placeholder
    input.dataset.key = k
    input.autocomplete = 'off'
    input.oninput = () => {
      obj[k] = read(input.value, v)
      changed()
    }
    return input
  }
  function form(target, object, items) {
    target.replaceChildren()
    for (const [k, label, v, ph] of items) {
      const node = el('label', label)
      const f = field(object, k, !!v, ph || '')
      node.append(f)
      target.append(node)
    }
  }
  function table(target, labels) {
    const t = el('table', ''),
      h = t.createTHead().insertRow()
    for (const label of labels) h.append(el('th', label))
    target.replaceChildren(t)
    return (...vals) => {
      const tr = t.insertRow()
      for (const val of vals) tr.insertCell().append(val == null ? '' : val)
      return tr
    }
  }
  function updateSource() {
    const selected = ids().length > 0
    $('cvWave').hidden = selected
    $('cvFit').hidden = !selected
    $('cvSuggest').disabled = !selected
    $('cvTabs').querySelector('[data-pane=fit]').disabled = !selected
    view.querySelector('[value=residual]').disabled = !selected
    view.querySelector('[value=profile]').disabled = cfg.system === 'surface'
    if (view.selectedOptions[0]?.disabled) view.value = 'current'
    text('cvUse', selected ? '应用至分析' : '加入数据分析')
    text('cvCompute', selected ? '计算对照' : '模拟')
    if (screen === 'fit' && !selected) tab('model')
  }
  function build() {
    const ads = cfg.system === 'surface'
    $('cvSystem').value = cfg.system
    $('cvPreset').value = Array.from($('cvPreset').options).some((o) => o.value === cfg.name)
      ? cfg.name
      : 'custom'
    $('cvDim').checked = cfg.dimensionless
    $('cvEq').checked = cfg.equilibrium
    $('cvResolve').checked = cfg.resolve
    $('cvGrid').value = cfg.grid
    $('cvSign').value = cfg.sign
    $('cvText').value = cfg.steps.map((q) => q.eq).join('\n')
    $('cvCustom').hidden = true
    $('cvEqList').hidden = true
    const row = table($('cvKinetics'), ['反应', 'k⁰ / kf', 'E°′ (V) / kb', 'α'])
    for (const q of cfg.steps) {
      const tr = row(q.eq, field(q, 'k'), field(q, 'p', q.electro), q.electro ? field(q, 'alpha') : '—')
      tr.cells[0].title = q.electro
        ? '单电子步骤，α 为阴极转移系数'
        : '化学反应，k 为对应正、逆反应的质量作用速率常数'
    }
    const sp = table($('cvSpecies'), [
      '物种',
      ads ? '表面浓度 / mol cm⁻²' : '初始浓度 / M',
      ...(!ads ? ['D / cm² s⁻¹'] : []),
    ])
    for (const s of cfg.species) sp(s.name, field(s, 'c'), ...(!ads ? [field(s, 'd')] : []))
    text(
      'cvKUnit',
      'k⁰ 用 ' +
        (ads ? 's⁻¹' : 'cm/s') +
        '。一级反应用 s⁻¹，二级反应用 ' +
        (ads ? 'cm² mol⁻¹ s⁻¹' : 'M⁻¹ s⁻¹') +
        '。',
    )
    form($('cvWave'), cfg, [
      ['init', '起始 / V', 1],
      ['low', '下限 / V', 1],
      ['high', '上限 / V', 1],
      ['rate', '扫速 / V s⁻¹'],
      ['segments', '段数'],
      ['step', '采样间隔 / V'],
    ])
    const dir = select([
      ['0', '先负扫'],
      ['1', '先正扫'],
    ])
    dir.value = cfg.positive ? '1' : '0'
    dir.onchange = () => {
      cfg.positive = dir.value === '1'
      changed()
    }
    dir.id = 'cvDir'
    $('cvWave').append(dir)
    form($('cvVars'), cfg, [
      ['temp', '温度 / °C'],
      ['area', '面积 / cm²'],
      ['ru', 'Ru / Ω'],
      ['cdl', '总 Cdl / µF'],
    ])
    $('cvVars').querySelector('[data-key=temp]').onchange = () =>
      run(async () => {
        await refreshRef()
        build()
      })
    form($('cvBounds'), cfg.fit, [
      ['low', '拟合下限 / V', 1, '全部'],
      ['high', '拟合上限 / V', 1, '全部'],
      ['skip', '每 n 点取一'],
      ['limit', '迭代上限'],
      ['target', '停止误差 / A', 0, '0'],
    ])
    const rate = el('label', '扫速 / V s⁻¹')
    rate.append(field(cfg.fit, 'override', false, '自动'))
    $('cvBounds').append(rate)
    updateSource()
  }
  async function refreshRef() {
    offset = await api('reference', { ...ref(), temp: cfg.temp })
    text(
      'cvRef',
      'RHE = E参比 ' +
        signed(offset) +
        ' V。' +
        (ids().length ? '扫描点与扫速来自所选数据。' : '电位按当前参比保存。'),
    )
  }
  async function parameters() {
    const r = await api('cvInspect', { settings: cfg })
    const tableRow = table($('cvParams'), ['变量', '初始值', '下限', '上限'])
    cfg.fit.bounds ??= {}
    for (const [k, info] of Object.entries(r.parameters)) {
      const label = el('label', ''),
        c = el('input', '')
      c.type = 'checkbox'
      c.value = k
      c.checked = cfg.fit.vary.includes(k)
      c.onchange = () => {
        cfg.fit.vary = Array.from($('cvParams').querySelectorAll(':checked'), (n) => n.value)
        changed()
      }
      label.append(c, info.label)
      label.title = info.unit
      const voltage = info.unit === 'V',
        p = info.path,
        property = p.at(-1)
      const obj = p.length === 1 ? cfg : cfg[p[0]][p[1]]
      const bounds = (cfg.fit.bounds[k] ??= ['', ''])
      const tr = tableRow(
        label,
        field(obj, property, voltage),
        field(bounds, 0, voltage, '自动'),
        field(bounds, 1, voltage, '自动'),
      )
      tr.title =
        info.unit +
        '　内置边界 ' +
        fmt(info.lo + (voltage ? shift() : 0)) +
        ' – ' +
        fmt(info.hi + (voltage ? shift() : 0))
    }
    if (r.derived.length) message('关联参数由热力学循环推算，未列为独立变量')
  }
  async function tab(name) {
    screen = name
    for (const b of $('cvTabs').children) b.classList.toggle('selected', b.dataset.pane === name)
    $('cvModelPage').hidden = name !== 'model'
    $('cvFitPage').hidden = name !== 'fit'
    $('cvResults').hidden = name !== 'result'
    $('cvEntry').scrollTop = 0
    if (name === 'fit') {
      build()
      await parameters()
    }
    if (name === 'model') build()
    if (name === 'result') results()
  }
  function results() {
    const body = $('cvResults')
    body.replaceChildren()
    if (!lastResult) {
      body.append(el('p', '完成模拟或拟合后可查看结果。'))
      return
    }
    if (stats) {
      body.append(el('h3', stats.converged ? '拟合结果' : '未收敛 · 当前估计'))
      body.append(el('p', stats.n + ' 点　RMSE ' + amp(stats.rmse) + '　‖误差‖₂ / N ' + amp(stats.error)))
      for (const w of stats.warnings) {
        const p = el('p', w)
        p.className = 'warning'
        body.append(p)
      }
      const target = el('div', '')
      body.append(target)
      const row = table(target, ['变量', '单位', '初始值', '拟合值', '标准误'])
      for (const p of stats.parameters)
        row(
          p.label,
          p.unit,
          display(p.initial, p.unit === 'V'),
          display(p.estimate, p.unit === 'V'),
          fmt(p.se, 4),
        ).title = p.unit
      body.append(
        el(
          'p',
          '电位标度为 ' +
            ($('cvScale').value === 'rhe' ? 'RHE' : '原参比') +
            '。标准误为局部线性近似。拟合优度本身无法确定反应机理。',
        ),
      )
    }
    if (lastResult.derived.length) {
      body.append(el('h3', '由闭合关系推算'))
      for (const k of lastResult.derived)
        body.append(el('p', cfg.steps[k.index].eq + '　' + fmt(k.old) + ' → ' + fmt(k.value)))
    }
    body.append(el('h3', '浓度与网格'))
    const target = el('div', '')
    body.append(target)
    const row = table(target, ['物种', '给定浓度', '实际初态'])
    cfg.species.forEach((s, i) => row(s.name, fmt(s.c), fmt(lastResult.initial[i])))
    for (const r of lastResult.rows)
      body.append(
        el('h3', r.name),
        el(
          'p',
          fmt(r.rate * 1000) +
            ' mV/s　' +
            r.n +
            ' 点　' +
            r.steps +
            ' 个时间步　' +
            r.nodes +
            ' 个空间节点',
        ),
        el(
          'p',
          '电流 ' + amp(r.min) + ' 至 ' + amp(r.max) + (r.rmse != null ? '　RMSE ' + amp(r.rmse) : ''),
        ),
        ...r.notes.map((x) => el('p', x)),
      )
  }
  function opts() {
    const value = {
      ids: ids(),
      basis: $('options').elements.basis.value,
      settings: cfg,
      stats,
      ref: { ...ref(), temp: cfg.temp },
      rate: cfg.fit.override || '',
    }
    if (value.ids.join() === checked().join() && activeSteps().length) value.recipe = activeSteps()
    return value
  }
  function style() {
    return {
      view: view.value,
      index: +$('cvFocus').value || 0,
      sample: +$('cvSlide').value,
      paper: { layout: paper().layout || 'single' },
    }
  }
  function stopAnimation() {
    clearTimeout(animation)
    animation = 0
    text('cvAnimate', '播放')
  }
  async function show() {
    if (!lastResult || !box.open) return
    const token = ++picture
    const r = lastResult.rows[+$('cvFocus').value || 0],
      profile = view.value === 'profile'
    $('cvTime').hidden = !profile
    $('cvFocus').hidden = lastResult.rows.length < 2 || ['current', 'residual'].includes(view.value)
    $('cvSlide').max = r.times.length - 1
    const t = style()
    text('cvClock', fmt(r.times[t.sample], 5) + ' s')
    const [svg] = await api('cvGraph', t)
    if (token !== picture || !box.open) return
    $('cvImage').src = 'data:image/svg+xml;base64,' + svg
    $('cvImage').hidden = false
    $('cvEmpty').hidden = true
    const info = $('cvInfo')
    info.replaceChildren()
    info.append(
      el('b', fmt(r.rate * 1000) + ' mV/s'),
      el('span', r.n + ' 点'),
      el('span', '电流范围 ' + amp(r.min) + ' 至 ' + amp(r.max)),
    )
    if (r.rmse != null) info.append(el('b', 'RMSE ' + amp(r.rmse)))
  }
  function controls(on) {
    working = on
    for (const n of [
      $('cvLeft'),
      source,
      $('cvLoad'),
      $('cvSave'),
      $('cvLegacy'),
      $('cvCompute'),
      $('cvFit'),
    ])
      n.inert = on
    $('cvCancel').hidden = !on
    for (const k of ['Use', 'Excel', 'Pdf', 'Svg']) $('cv' + k).disabled = on || !lastResult
  }
  async function execute(fit = false) {
    if (working) return
    if (!$('cvCustom').hidden) throw Error('请先点“更新物种与步骤”或收起反应式编辑框')
    const token = ++runSerial
    stopAnimation()
    stopping = false
    picture++
    controls(true)
    lastResult = null
    $('cvImage').hidden = true
    $('cvEmpty').hidden = false
    text('cvEmpty', fit ? '正在拟合…' : '正在计算…')
    try {
      await refreshRef()
      await api('cvStart', { ...opts(), fit })
      while (true) {
        await new Promise((done) => setTimeout(done, 115))
        const r = await api('cvPoll', { stop: stopping || token !== runSerial })
        if (!r.active) {
          if (stopping || r.cancelled || token !== runSerial) {
            message('已停止计算')
            text('cvEmpty', '已停止计算')
            return
          }
          if (r.error) throw Error(r.error)
          lastResult = r.result
          break
        }
        const g = r.progress
        message(
          (g.count
            ? '第 ' + g.count + ' 次计算　当前最小 ‖误差‖₂ / N ' + fmt(g.best, 5) + ' A'
            : g.curve
              ? '第 ' + g.curve + ' 条曲线　' + g.sample + ' / ' + g.points + ' 点'
              : '初始化') +
            '　' +
            r.elapsed.toFixed(1) +
            ' s',
        )
      }
      cfg = clone(lastResult.settings)
      stats = lastResult.stats
      build()
      const s = $('cvFocus')
      s.replaceChildren()
      lastResult.rows.forEach((r, i) => s.add(new Option(r.name, i)))
      await show()
      if (fit || screen === 'result') await tab('result')
      message(
        stats
          ? stats.converged
            ? '拟合完成。可在左侧查看结果和标准误。'
            : '尚未收敛，请复核参数与边界。'
          : '计算完成',
        stats && !stats.converged,
      )
    } catch (e) {
      text('cvEmpty', e.message)
      throw e
    } finally {
      controls(false)
    }
  }

  async function replaceModel(key, system) {
    const next = await api('cvPreset', { key, system })
    if (cfg) {
      for (const k of [
        'temp',
        'area',
        'init',
        'low',
        'high',
        'positive',
        'segments',
        'step',
        'rate',
        'ru',
        'cdl',
        'grid',
        'sign',
      ])
        next[k] = cfg[k]
    }
    cfg = next
    changed()
    await tab('model')
  }
  function close() {
    stopping = true
    runSerial++
    stopAnimation()
    picture++
    clearTimeout(pending)
    box.close()
  }
  async function apply() {
    if (working || !lastResult) return
    const p = opts()
    if (!ids().length) {
      const data = await api('cvAdd')
      close()
      resetAnalysis()
      // The model's specified conditions belong to these generated curves,
      // not to the current measurement draft or to other imported records.
      drawFiles(...data, [], true, { ref: p.ref, area: cfg.area, basis: 'raw' })
      text('live', '模拟 CV · 非仪器采集')
      return
    }
    active = clone({ settings: cfg, stats, rate: p.rate, ...style() })
    const selected = ids()
    close()
    $('temp').value = cfg.temp
    reflayout()
    panel(false)
    mode('cvmodel')
    $('cvViewMain').value = active.view
    selectFiles(selected)
  }
  function restore(value) {
    active = clone(value)
    $('cvViewMain').value = value.view || 'current'
  }
  function get() {
    if (!active) return null
    return { ...active, view: $('cvViewMain').value || active.view }
  }
  function render(summary) {
    const s = summary.stats,
      d = summary.rows[0]
    text('plotName', s?.converged ? 'CV 机理拟合' : 'CV 模型对照')
    text('resultTitle', s ? '拟合参数' : '模型参数')
    text('readout', '')
    $('readout').append(
      el('span', summary.settings.name),
      el('b', summary.rows.length + ' 组扫描'),
      el('span', 'RMSE'),
      el('b', amp(s?.rmse ?? d.rmse)),
    )
    const box = $('notes')
    if (s) {
      for (const w of s.warnings) box.append(el('p', w))
      for (const p of s.parameters) {
        const a = el('article', '')
        a.append(
          el('b', p.label),
          el('span', fmt(p.estimate) + ' ' + p.unit),
          el('span', '标准误 ' + fmt(p.se, 4)),
        )
        box.append(a)
      }
    } else {
      box.append(el('p', '当前选择与已拟合数据不同，显示参数对照。'))
      for (const r of summary.settings.steps)
        box.append(el('p', r.eq + '　' + fmt(r.k) + '　' + fmt(r.p)))
    }
    for (const r of summary.rows) {
      const a = el('article', '')
      a.append(
        el('b', r.name),
        el('span', fmt(1000 * r.rate) + ' mV/s'),
        el('span', 'RMSE ' + fmt(r.rmse) + ' A'),
      )
      box.append(a)
    }
    text('hint', '拟合参数按原始参比保存，曲线显示 RHE。Excel 含剖面、参数与残差。')
  }
  async function open() {
    if (playing) throw Error('记录结束后可编辑模拟机理')
    if (working) throw Error('正在停止上一轮，请稍后打开')
    const options = checked().filter(
      (i) => files[i][1] === 'E' && (!files[i][4] || ['CV', 'LSV', 'TAFEL'].includes(files[i][4])),
    )
    if (!loaded) {
      const names = await api('cvCatalog')
      for (const k of names) $('cvPreset').add(new Option(k, k))
      $('cvPreset').add(new Option('自定义…', 'custom'))
      loaded = true
    }
    source.replaceChildren(new Option('独立模拟 · 自设扫描', 'none'))
    if (options.length === checked().length && options.length > 1 && options.length <= 12)
      source.add(new Option('联合拟合所选 ' + options.length + ' 条曲线', 'selected'))
    files.forEach(([name, k, n, r, t], i) => {
      if (k === 'E' && (!t || ['CV', 'LSV', 'TAFEL'].includes(t)))
        source.add(new Option(name + (r ? '　' + r + ' mV/s' : ''), i))
    })
    if (viewIsData() && options.length)
      source.value =
        options.length > 1 && source.querySelector('option[value=selected]')
          ? 'selected'
          : String(options[0])
    const stored = ids().length === 1 ? await api('cvRestore', { ids: ids() }) : null
    if ($('mode').value === 'cvmodel' && active && viewIsData()) {
      cfg = clone(active.settings)
      stats = active.stats
      view.value = active.view || 'current'
    } else {
      cfg = stored || cfg || (await api('cvPreset', { key: 'E', system: 'diffusion' }))
      cfg.temp = +$('temp').value
      cfg.area = +$('area').value || cfg.area
      stats = null
      view.value = 'current'
    }
    stopAnimation()
    lastResult = null
    controls(false)
    $('cvImage').hidden = true
    $('cvEmpty').hidden = false
    $('cvTime').hidden = true
    text('cvInfo', '')
    text('cvEmpty', '正在准备…')
    message('')
    box.showModal()
    await refreshRef()
    await tab('model')
    await execute()
  }
  function viewIsData() {
    return !document.body.classList.contains('planView')
  }
  for (const b of $('cvTabs').children) b.onclick = () => run(() => tab(b.dataset.pane))
  for (const [k, key] of [
    ['Dim', 'dimensionless'],
    ['Eq', 'equilibrium'],
    ['Resolve', 'resolve'],
    ['Grid', 'grid'],
    ['Sign', 'sign'],
  ]) {
    $('cv' + k).onchange = (e) => {
      cfg[key] = e.target.type === 'checkbox' ? e.target.checked : e.target.value
      changed()
    }
  }
  $('cvScale').onchange = () => run(() => tab(screen))
  $('cvPreset').onchange = (e) =>
    run(async () => {
      if (e.target.value === 'custom') {
        $('cvCustom').hidden = false
        $('cvText').focus()
        return
      }
      await replaceModel(e.target.value, cfg.system)
    })
  $('cvSystem').onchange = (e) =>
    run(async () => {
      const next = e.target.value
      if ($('cvPreset').value !== 'custom') return replaceModel($('cvPreset').value, next)
      const fields = await api('cvParse', { text: cfg.steps.map((q) => q.eq).join('\n'), system: next })
      Object.assign(cfg, fields, { system: next })
      cfg.fit.vary = []
      cfg.fit.bounds = {}
      changed()
      build()
    })
  source.onchange = () =>
    run(async () => {
      changed()
      build()
      await refreshRef()
      await execute()
    })
  view.onchange = $('cvFocus').onchange = () =>
    run(async () => {
      stopAnimation()
      await show()
    })
  $('cvSlide').oninput = () => {
    stopAnimation()
    clearTimeout(pending)
    pending = setTimeout(() => run(show), 65)
  }
  on('Animate', async () => {
    if (animation) {
      stopAnimation()
      return
    }
    const slider = $('cvSlide')
    if (+slider.value >= +slider.max) slider.value = 0
    text('cvAnimate', '暂停')
    const tick = async () => {
      if (!animation || !box.open || view.value !== 'profile') return
      await show()
      if (!animation || +slider.value >= +slider.max) {
        stopAnimation()
        return
      }
      slider.value = +slider.value + 1
      animation = setTimeout(() => run(tick), 50)
    }
    animation = setTimeout(() => run(tick), 0)
  })
  on('Edit', () => {
    $('cvCustom').hidden = !$('cvCustom').hidden
  })
  on('Parse', async () => {
    const body = await api('cvParse', { text: $('cvText').value, system: cfg.system })
    const same = (list, other, key) => list.map((q) => other.find((z) => z[key] === q[key]) || q)
    cfg.steps = same(body.steps, cfg.steps, 'eq')
    cfg.species = same(body.species, cfg.species, 'name')
    cfg.name = '自定义'
    cfg.fit.vary = []
    cfg.fit.bounds = {}
    changed()
    build()
  })
  on('Equil', async () => {
    const v = await api('cvInspect', { settings: cfg, equilibrium: true })
    const list = $('cvEqList')
    list.hidden = false
    list.textContent =
      '起始电位处　' + cfg.species.map((s, i) => s.name + ' ' + fmt(v.equilibrium[i], 5)).join('　')
    message('按详细平衡和物种守恒求解。勾选“先求平衡浓度”即可用于模拟。')
  })
  on('FixAll', async () => {
    cfg.fit.vary = []
    changed()
    await parameters()
  })
  on('Suggest', async () => {
    const v = await api('cvSuggest', opts())
    cfg.fit.low = v.low
    cfg.fit.high = v.high
    if (cfg.steps.filter((q) => q.electro).length === 1) cfg.steps.find((q) => q.electro).p = v.e0
    changed()
    await tab('fit')
    message(
      '以首条曲线的两个电流极值估计，请复核。' + (cfg.sign === v.sign ? '' : '注意电流方向可能相反。'),
    )
  })
  on('Load', async () => {
    const v = await api('cvOpen')
    if (!v) return
    cfg = v.settings
    if (cfg.ref)
      for (const k of ['kind', 'offset', 'ph'])
        if (cfg.ref[k] !== ref()[k]) {
          message('文件参比条件不同，保留当前参比')
          break
        }
    source.value = 'none'
    changed()
    await refreshRef()
    await tab('model')
    await execute()
  })
  for (const [k, format] of [
    ['Save', 'json'],
    ['Legacy', 'sim'],
  ]) {
    on(k, async () => {
      const result = await api('cvSave', {
        settings: { ...cfg, ref: { ...ref(), temp: cfg.temp } },
        format,
      })
      message(result + (format === 'sim' ? '　仅保存原厂格式字段，电位为原参比。' : ''))
    })
  }
  for (const [k, format] of [
    ['Excel', 'xlsx'],
    ['Pdf', 'pdf'],
    ['Svg', 'svg'],
  ])
    on(k, async () => message(await api('cvExport', { ...style(), format })))
  on('Compute', () => execute())
  on('Fit', () => execute(true))
  on('Use', apply)
  on('Exit', close)
  on('Cancel', () => {
    stopping = true
    message('正在停止…')
  })
  box.oncancel = (e) => {
    e.preventDefault()
    if (working) stopping = true
    else close()
  }
  box.onkeydown = (e) => {
    if (e.ctrlKey && e.key === 'Enter') {
      e.preventDefault()
      run(() => execute())
    }
  }
  $('cvViewMain').replaceChildren(...Array.from(view.options, (o) => o.cloneNode(true)))
  bind('cvSim', open)
  bind('cvReopen', open)
  return { open, restore, get, render }
})()
