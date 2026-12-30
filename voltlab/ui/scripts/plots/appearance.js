'use strict'
const appearanceUI = (() => {
  const form = $('styleForm')
  const field = (k) => form.elements.namedItem(k)
  const lines = [
    ['', '随预设'],
    ['solid', '实线'],
    ['dashed', '虚线'],
    ['dotted', '点线'],
    ['dashdot', '点划线'],
    ['none', '无线条'],
  ]
  const points = [
    ['', '随预设'],
    ['off', '隐藏'],
    ['circle', '圆点'],
    ['square', '方块'],
    ['triangle', '三角'],
    ['diamond', '菱形'],
    ['cross', '叉号'],
    ['plus', '加号'],
  ]
  const key = (r) => JSON.stringify([r.name, r.which || 0])
  function show(g, labels) {
    const timed = !!g.timeAxis
    $('timeUnits').hidden = $('timeAxisInputHint').hidden = !timed
    for (const [key, title] of [
      ['xmin', '下限'],
      ['xmax', '上限'],
      ['xstep', '间隔'],
    ])
      field(key).parentElement.firstChild.textContent = 'X ' + title + (timed ? ' / s' : '')
    $('chargeUnits').hidden = !labels[1].startsWith('Charge (')
    $('voltageUnits').hidden = !labels[1].startsWith('Voltage (')
    $('currentUnits').hidden =
      !$('chargeUnits').hidden || !$('voltageUnits').hidden || $('mode').value === 'currentRatio'
    field('xLabel').placeholder = g.timeAxis?.label || labels[0]
    field('yLabel').placeholder = labels[1]
    $('curveAppearance').disabled = !!g.managed || !g.traces?.length
    $('curveAppearance').title = g.managed
      ? '拟合与模型图保留模型线和残差的约定样式'
      : '单独编辑标签、颜色、连线和符号 · 也可双击图例'
  }
  function edit() {
    if (!$('plot').hasAttribute('src') || !axes?.traces || axes.managed)
      throw Error('图形更新好后可编辑曲线')
    const old = JSON.parse(field('series').value || '[]')
    const rows = el('div', '')
    rows.id = 'curveEdit'
    const head = el('div', '')
    for (const label of ['来源', '图例文字', '颜色', '连线', '数据点', ''])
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
      label.setAttribute('aria-label', name + ' 的图例')
      chip.type = 'color'
      chip.value = color
      chip.setAttribute('aria-label', name + ' 的线条颜色')
      const stroke = select(lines),
        mark = select(points)
      stroke.value = line
      mark.value = marker
      stroke.onchange = () => {
        if (stroke.value === 'none' && (!mark.value || mark.value === 'off')) mark.value = 'circle'
      }
      const reset = btn('重置', () => {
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
    const apply = btn('应用到图形', () => {
      const edits = editors.map((fn) => fn())
      if (edits.some((t) => t.line === 'none' && (!t.marker || t.marker === 'off')))
        throw Error('隐藏连线时，请选择一款数据点符号')
      const changed = new Set(edits.map(key))
      const all = old
        .filter((t) => !changed.has(key(t)))
        .concat(edits.filter((t) => t.alias || t.color || t.line || t.marker))
      if (all.length > 2000) throw Error('每组最多编辑 2000 条曲线')
      field('series').value = JSON.stringify(all)
      $('box').close()
      schedule(0)
    })
    apply.className = 'primary'
    const crowded = axes.traces.length > 7 || axes.traces.some((t) => t.label.length > 38)
    dialog('曲线和图例', [
      el(
        'p',
        '标签只用于图形，不改原文件名和数值。清空标签后使用文件名，未命名曲线按方法与序号标记；可在图形设置中显式选择扫速图例，或逐条填写别名。',
      ),
      ...(crowded ? [el('p', '长名称会自动分行。若图例覆盖数据，可填写简短别名或调整图例位置。')] : []),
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
      throw Error('请等待当前图形生成')
    const c = el('canvas', '')
    c.width = 2400
    c.height = Math.max(1, Math.round((c.width * image.naturalHeight) / image.naturalWidth))
    const ctx = c.getContext('2d')
    ctx.fillStyle = '#fff'
    ctx.fillRect(0, 0, c.width, c.height)
    ctx.drawImage(image, 0, 0, c.width, c.height)
    const data = new Promise((resolve, reject) =>
      c.toBlob((blob) => (blob ? resolve(blob) : reject(Error('图像生成失败'))), 'image/png'),
    )
    try {
      await navigator.clipboard.write([new ClipboardItem({ 'image/png': data })])
    } catch {
      await api('plotClipboard', c.toDataURL('image/png').split(',')[1])
    }
    if (!$('box').open) status('图形已复制 · 宽 2,400 像素')
    else text('feedback', '图形已复制')
  }
  async function attach() {
    // A reusable plot preference, independent of any individual file name.
    const mode = select([
      ['file', '文件名 / 方法编号'],
      ['rate', '扫速（mV/s）'],
    ])
    mode.name = 'legendLabels'
    mode.id = 'legendLabels'
    mode.title = '仅用已记录的扫速；缺失时沿用文件名或方法编号'
    const label = el('label', '图例内容')
    label.append(mode)
    $('curveAppearance').before(label)
    try {
      const defaults = await api('readPlotStyle')
      formSet(form, defaults)
      styles.curve = { ...defaults }
    } catch {
      status('无法读取个人设置，已使用期刊预设', true)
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
      status('已保存个人图形设置，下次启动时自动应用')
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
  return { show, attach, copy, editAxis }
})()
