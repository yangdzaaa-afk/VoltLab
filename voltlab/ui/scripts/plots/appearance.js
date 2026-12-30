'use strict'

const appearanceText = (zh, en) =>
  typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)
const appearanceUI = (() => {
  const form = $('styleForm')
  const field = (k) => form.elements.namedItem(k)
  const lines = () => [
    ['', appearanceText('随预设', 'Use preset')],
    ['solid', appearanceText('实线', 'Solid')],
    ['dashed', appearanceText('虚线', 'Dashed')],
    ['dotted', appearanceText('点线', 'Dotted')],
    ['dashdot', appearanceText('点划线', 'Dash-dot')],
    ['none', appearanceText('无线条', 'No line')],
  ]
  const points = () => [
    ['', appearanceText('随预设', 'Use preset')],
    ['off', appearanceText('隐藏', 'Hidden')],
    ['circle', appearanceText('圆点', 'Circle')],
    ['square', appearanceText('方块', 'Square')],
    ['triangle', appearanceText('三角', 'Triangle')],
    ['diamond', appearanceText('菱形', 'Diamond')],
    ['cross', appearanceText('叉号', 'Cross')],
    ['plus', appearanceText('加号', 'Plus')],
  ]
  const key = (r) => JSON.stringify([r.name, r.which || 0])
  function axisLabels(g) {
    const timed = !!g?.timeAxis
    for (const axis of ['x', 'y']) {
      for (const [key, title] of [
        ['min', appearanceText('下限', 'Minimum')],
        ['max', appearanceText('上限', 'Maximum')],
        ['step', appearanceText('间隔', 'Interval')],
      ]) {
        const node = field(axis + key)
        if (!node) continue
        node.parentElement.firstChild.textContent = axis.toUpperCase() + ' ' + title + (axis === 'x' && timed ? ' / s' : '')
        node.placeholder = appearanceText('自动', 'Auto')
      }
    }
  }
  function refreshLanguage() {
    const mode = $('legendLabels')
    if (mode) {
      mode.parentElement.firstChild.nodeValue = appearanceText('图例内容', 'Legend content')
      mode.options[0].textContent = appearanceText('文件名 / 方法编号', 'Filename / method index')
      mode.options[1].textContent = appearanceText('扫速（mV/s）', 'Scan rate (mV/s)')
      mode.title = appearanceText('仅用已记录的扫速；缺失时沿用文件名或方法编号',
        'Use recorded scan rates only; otherwise use filename or method index')
    }
    axisLabels(typeof axes === 'undefined' ? null : axes)
    if (typeof axes !== 'undefined' && axes?.labels) updateCurveTooltip(axes)
  }
  function show(g, labels) {
    const timed = !!g.timeAxis
    $('timeUnits').hidden = $('timeAxisInputHint').hidden = !timed
    axisLabels(g)
    $('chargeUnits').hidden = !labels[1].startsWith('Charge (')
    $('voltageUnits').hidden = !labels[1].startsWith('Voltage (')
    $('currentUnits').hidden =
      !$('chargeUnits').hidden || !$('voltageUnits').hidden || $('mode').value === 'currentRatio'
    field('xLabel').placeholder = g.timeAxis?.label || labels[0]
    field('yLabel').placeholder = labels[1]
    $('curveAppearance').disabled = !!g.managed || !g.traces?.length
    updateCurveTooltip(g)
  }
  function updateCurveTooltip(g) {
    $('curveAppearance').title = g.managed
      ? appearanceText('拟合与模型图保留模型线和残差的约定样式', 'Fit and model plots retain their prescribed line and residual styles')
      : appearanceText('单独编辑标签、颜色、连线和符号 · 也可双击图例', 'Edit labels, colors, lines and symbols individually; double-click the legend')
  }
  function edit() {
    if (!$('plot').hasAttribute('src') || !axes?.traces || axes.managed)
      throw Error(appearanceText('图形更新好后可编辑曲线', 'Wait for the figure to update before editing curves'))
    const old = JSON.parse(field('series').value || '[]')
    const rows = el('div', '')
    rows.id = 'curveEdit'
    const head = el('div', '')
    for (const label of [appearanceText('来源', 'Source'), appearanceText('图例文字', 'Legend text'), appearanceText('颜色', 'Color'), appearanceText('连线', 'Line'), appearanceText('数据点', 'Marker'), ''])
      head.append(el('strong', label))
    rows.append(head)
    const editors = axes.traces.map((trace) => {
      const { name, which, alias, color, line, marker, defaultLabel, defaultColor } = trace
      const row = el('div', ''),
        source = el('span', name === 'plan' ? methods[tech][0] : name)
      source.title = source.textContent
      const label = el('input', ''),
        chip = el('input', '')
      label.maxLength = 36
      label.placeholder = defaultLabel
      label.value = alias
      label.setAttribute('aria-label', name + appearanceText(' 的图例', ' legend'))
      chip.type = 'color'
      chip.value = color
      chip.setAttribute('aria-label', name + appearanceText(' 的线条颜色', ' line color'))
      const stroke = select(lines()),
        mark = select(points())
      stroke.value = line
      mark.value = marker
      stroke.onchange = () => {
        if (stroke.value === 'none' && (!mark.value || mark.value === 'off')) mark.value = 'circle'
      }
      const reset = btn(appearanceText('重置', 'Reset'), () => {
        chip.value = defaultColor
        stroke.value = mark.value = label.value = ''
      })
      row.append(source, label, chip, stroke, mark, reset)
      rows.append(row)
      return () => ({
        name,
        which,
        alias: label.value.trim(),
        color: chip.value !== defaultColor ? chip.value : '',
        line: stroke.value,
        marker: mark.value,
      })
    })
    const apply = btn(appearanceText('应用到图形', 'Apply to figure'), () => {
      const edits = editors.map((fn) => fn())
      if (edits.some((t) => t.line === 'none' && (!t.marker || t.marker === 'off')))
        throw Error(appearanceText('隐藏连线时，请选择一款数据点符号', 'Choose a marker when hiding the line'))
      const changed = new Set(edits.map(key))
      const all = old
        .filter((t) => !changed.has(key(t)))
        .concat(edits.filter((t) => t.alias || t.color || t.line || t.marker))
      if (all.length > 2000) throw Error(appearanceText('每组最多编辑 2000 条曲线', 'At most 2000 curves may be edited per group'))
      field('series').value = JSON.stringify(all)
      $('box').close()
      schedule(0)
    })
    apply.className = 'primary'
    const crowded = axes.traces.length > 7 || axes.traces.some((t) => t.label.length > 38)
    dialog(appearanceText('曲线和图例', 'Curves and legend'), [
      el(
        'p',
        appearanceText('标签只用于图形，不改原文件名和数值。清空标签后使用文件名，未命名曲线按方法与序号标记；可在图形设置中显式选择扫速图例，或逐条填写别名。', 'Labels affect only the figure, not filenames or data. Clear a label to restore the filename; unnamed curves use method and index. Select scan-rate labels in figure settings, or enter custom labels for individual curves.'),
      ),
      ...(crowded ? [el('p', appearanceText('长名称会自动分行。若图例覆盖数据，可填写简短别名或调整图例位置。', 'Long labels wrap automatically. If the legend covers data, use a shorter label or reposition the legend.'))] : []),
      rows,
      apply,
    ])
  }
  function editAxis(axis, title = false) {
    if (!['x', 'y'].includes(axis) || !$('plot').hasAttribute('src')) return
    const control = field(axis + (title ? 'Label' : 'min'))
    if (!control) return
    if (document.body.classList.contains('focus')) $('focus').click()
    panel(true)
    if (title) $('typeSettings').open = true
    control.focus()
    control.select()
    control.scrollIntoView({ block: 'nearest' })
  }
  async function copy(image = $('plot')) {
    if (!image.src || !image.naturalWidth || image.classList.contains('pending'))
      throw Error(appearanceText('请等待当前图形生成', 'Wait for the current figure to render'))
    const c = el('canvas', '')
    c.width = 2400
    c.height = Math.max(1, Math.round((c.width * image.naturalHeight) / image.naturalWidth))
    const ctx = c.getContext('2d')
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, c.width, c.height)
    ctx.drawImage(image, 0, 0, c.width, c.height)
    const data = new Promise((resolve, reject) =>
      c.toBlob((blob) => (blob ? resolve(blob) : reject(Error(appearanceText('图像生成失败', 'Image generation failed')))), 'image/png'),
    )
    try {
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': data })])
    } catch {
      await api('plotClipboard', c.toDataURL('image/png').split(',')[1])
    }
    if (!$('box').open) status(appearanceText('图形已复制 · 宽 2,400 像素', 'Figure copied · 2,400 pixels wide'))
    else text('feedback', appearanceText('图形已复制', 'Figure copied'))
  }
  async function attach() {
    // A reusable plot preference, independent of any individual file name.
    const mode = select([
      ['file', appearanceText('文件名 / 方法编号', 'Filename / method index')],
      ['rate', appearanceText('扫速（mV/s）', 'Scan rate (mV/s)')],
    ])
    mode.name = 'legendLabels'
    mode.id = 'legendLabels'
    mode.title = appearanceText('仅用已记录的扫速；缺失时沿用文件名或方法编号', 'Use recorded scan rates only; otherwise use filename or method index')
    const label = el('label', appearanceText('图例内容', 'Legend content'))
    label.append(mode)
    $('curveAppearance').before(label)
    try {
      const defaults = await api('readPlotStyle')
      formSet(form, defaults)
      styles.curve = { ...defaults }
    } catch {
      status(appearanceText('无法读取个人设置，已使用期刊预设', 'Could not load personal settings; using the journal preset'), true)
    }
    bind('curveAppearance', edit)
    bind('copyChart', () => copy())
    bind('readPlotProfile', async () => {
      const defaults = await api('readPlotStyle')
      formSet(form, { legendLabels: 'file', ...defaults })
      schedule(0)
    })
    bind('writePlotProfile', async () => {
      await api('savePlotStyle', paper())
      status(appearanceText('已保存个人图形设置，下次启动时自动应用', 'Personal figure settings saved for the next launch'))
    })
    document.addEventListener('keydown', (e) => {
      if (
        e.ctrlKey &&
        e.shiftKey &&
        e.key.toLowerCase() === 'c' &&
        !document.querySelector('dialog[open]')
      ) {
        e.preventDefault()
        $('copyChart').click()
      }
    })
  }
  return { show, attach, copy, editAxis, refreshLanguage }
})()
