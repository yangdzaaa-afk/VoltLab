'use strict'

const pointText = (zh, en) =>
  typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)

// Only the plot and the sample under the cursor cross the desktop bridge.
function pointBench(panel, journal, menu, args, apply, current = () => true) {
  const root = el('section', '')
  root.id = 'pointBench'
  root.className = 'baselineBench'
  root.hidden = true
  panel.append(root)
  const toolbar = el('div', ''),
    controls = el('div', '')
  toolbar.className = 'baselineToolbar'
  controls.className = 'baselineViews'
  const trace = select([]),
    part = select([])
  trace.id = 'pointTrace'
  trace.setAttribute('aria-label', pointText('预览曲线', 'Preview curve'))
  part.id = 'pointPart'
  part.setAttribute('aria-label', pointText('预览扫描段', 'Preview sweep segment'))
  const prev = btn(pointText('上一点', 'Previous point'), () => step(-1)),
    next = btn(pointText('下一点', 'Next point'), () => step(1))
  const reset = btn(pointText('撤回本次调整', 'Undo this edit'), () => selectPoint(selected))
  const start = btn(pointText('保留为首点', 'Keep as first point'), () => trim('start'))
  const end = btn(pointText('保留为末点', 'Keep as last point'), () => trim('end'))
  toolbar.append(trace, part)
  controls.append(prev, next, start, end, reset)
  const stage = el('div', ''),
    img = el('img', ''),
    pad = el('canvas', '')
  stage.className = 'baselineStage'
  img.alt = pointText('当前信号和待修改的采样点', 'Current signal and selected sample')
  pad.id = 'pointPad'
  pad.tabIndex = 0
  pad.setAttribute('aria-label', pointText('左右键按采集顺序选点，修改单点时可垂直拖动', 'Use left and right keys to select in acquisition order. Drag vertically to edit a sample'))
  stage.append(img, pad)
  const caption = el('div', ''),
    hint = el('p', '')
  caption.id = 'pointCaption'
  hint.className = 'baselineHint'
  hint.setAttribute('role', 'status')
  root.append(toolbar, controls, stage, caption, hint)
  const field = (name) => args.querySelector('[name="' + name + '"]')
  const fmt = (n) => String(+n.toPrecision(7))
  const unit = (label) => label.match(/\(([^()]*)\)$/)?.[1] || ''
  const shown = (value) => (value + data.offset) * data.gain
  let candidate = NaN,
    indexTimer = null
  let data = null,
    selected = null,
    moving = null,
    token = 0,
    job = 0,
    pending = 0
  let hover = null,
    nextHover = null,
    looking = false
  const cutting = () => menu.value === 'snip'
  const isCurrent = () => !root.hidden && root.isConnected && $('box').open && current()

  function closeView() {
    token++
    job++
    pending++
    clearTimeout(indexTimer)
    indexTimer = null
    candidate = NaN
    moving = selected = hover = nextHover = null
    if (data) api('pointClose', { token: data.token }).catch(issue)
    data = null
    img.removeAttribute('src')
    pad.getContext('2d').clearRect(0, 0, pad.width, pad.height)
    caption.textContent = ''
  }
  function update() {
    closeView()
    root.hidden = !['snip', 'replace'].includes(menu.value)
    if (root.hidden) return
    panel.classList.add('previewing')
    journal.hidden = true
    start.hidden = end.hidden = !cutting()
    reset.hidden = cutting()
    trace.replaceChildren()
    part.replaceChildren()
    if (field('note')) field('note').maxLength = 240
    if (playing) return error(pointText('请先结束当前记录，再修改采样点。', 'Finish the current record before editing samples.'))
    // signalEditor builds this panel before mounting it in the dialog.
    // Do not start any preview for an editor already replaced/closed.
    const ticket = token
    queueMicrotask(() => {
      if (ticket === token && isCurrent()) guard(() => render(1))
    })
  }
  function error(message) {
    hint.textContent = message
    hint.classList.add('error')
    apply.disabled = true
  }
  function chooseOptions(s, pairs, value) {
    s.replaceChildren(...pairs.map(([key, label]) => new Option(label, String(key))))
    s.value = String(value)
  }
  async function render(index, branch = null) {
    if (!isCurrent()) return
    const activeTrace = Number(trace.value || 0)
    if (!cutting()) field('index').disabled = field('value').disabled = true
    closeView()
    const task = token
    apply.disabled = true
    hint.classList.remove('error')
    hint.textContent = pointText('正在读取数据…', 'Reading data…')
    const req = payload()
    req.o.recipe = recipe.steps
    try {
      const result = await api('pointPreview', {
        ...req,
        operation: menu.value,
        index,
        part: branch,
        trace: activeTrace,
      })
      if (task !== token || !isCurrent()) {
        await api('pointClose', { token: result.token })
        return
      }
      data = result
      if (!cutting()) field('index').disabled = false
      chooseOptions(
        trace,
        data.names.map((n, i) => [i, n]),
        data.trace,
      )
      chooseOptions(
        part,
        Array.from({ length: data.segments }, (_, i) => [i + 1, pointText(`第 ${i + 1} 段`, `Segment ${i + 1}`)]),
        data.part,
      )
      part.hidden = data.segments < 2
      img.src = 'data:image/svg+xml;base64,' + data.svg
      selectPoint(data.selected)
    } catch (e) {
      if (task === token && isCurrent()) {
        if (field('index')) field('index').disabled = false
        error(e.message)
      }
    }
  }
  function setValue(value) {
    // Display rounded values, but retain the exact original or the computed drag result.
    candidate = value
    const input = field('value')
    input.value = fmt(shown(value))
    input.title = String(value) + ' ' + data.unit + pointText(' · 文件单位', ' · File units')
    input.parentElement.querySelector('label').textContent = pointText('新值 / ', 'New value / ') + unit(data.labels[1])
  }
  function selectPoint(point, changed = false) {
    if (!point || !data) return
    clearTimeout(indexTimer)
    indexTimer = null
    selected = point
    hover = nextHover = null
    pending++
    if (!cutting()) {
      field('index').value = point.index
      field('value').disabled = false
      setValue(changed ? point.new : point.value)
    }
    prev.disabled = point.index === 1
    next.disabled = point.index === data.count
    refresh()
  }
  function trim(side) {
    if (!data || !selected) return
    field(side).value = side === 'start' ? selected.index - 1 : data.count - selected.index
    refresh()
  }
  function step(change) {
    if (selected) return moveTo(selected.index + change)
  }
  async function moveTo(index) {
    if (!data) return
    if (!Number.isInteger(index) || index < 1 || index > data.count)
      return error(pointText(`点序号应在 1 到 ${data.count} 之间`, `Point index must be between 1 and ${data.count}`))
    if (index < data.start || index > data.end) return render(index)
    await choose({ index })
  }
  async function choose(query) {
    if (!data || !isCurrent()) return
    const current = ++job
    apply.disabled = true
    try {
      const point = await api('pointSelection', { ...query, token: data.token })
      if (current === job && isCurrent()) selectPoint(point, 'new' in point)
    } catch (e) {
      if (current === job && isCurrent()) error(e.message)
    }
  }
  function refresh() {
    if (!selected || !data) return
    const p = hover || selected
    const pos = pointText(`第 ${p.index} / ${data.count} 点`, `Point ${p.index} / ${data.count}`)
    const xunit = unit(data.labels[0]),
      yunit = unit(data.labels[1])
    const note = [pos, xunit ? fmt(p.xy[0]) + ' ' + xunit : '', fmt(p.xy[1]) + ' ' + yunit]
      .filter(Boolean)
      .join('　·　')
    apply.disabled = true
    hint.classList.remove('error')
    if (cutting()) {
      const a = Number(field('start').value),
        b = Number(field('end').value)
      const remaining = data.count - a - b
      const max =
        field('rule').value === 'chi' ? Math.max(0, Math.floor(data.count / 2) - 1) : data.count - 2
      const valid = Number.isInteger(a) && Number.isInteger(b) && Math.min(a, b) >= 0 && a + b <= max
      if (!valid) error(pointText(`首尾合计最多去除 ${max} 个点，请使用非负整数。`, `Trim at most ${max} points in total. Use nonnegative integers.`))
      else {
        apply.disabled = a + b === 0
        hint.textContent =
          pointText(`保留第 ${a + 1} 至 ${data.count - b} 点，共 ${remaining} 点。首尾合计最多去除 ${max} 点。`,
            `Keep points ${a + 1} to ${data.count - b} (${remaining} points). Trim at most ${max} points in total.`)
      }
    } else {
      const changed = candidate !== selected.value
      if (!Number.isFinite(candidate)) error(pointText('请填写有效数值，单位 ', 'Enter a valid value in units of ') + yunit)
      else if (Number(field('index').value) !== selected.index) error(pointText('请先确认点序号', 'Confirm the point index first'))
      else {
        apply.disabled = !changed || !!moving || indexTimer !== null
        hint.textContent = changed
          ? pointText(`第 ${selected.index} 点　`, `Point ${selected.index}　`) +
            fmt(selected.xy[1]) +
            ' → ' +
            fmt(shown(candidate)) +
            ' ' +
            yunit +
            pointText('　·　可撤销', '　·　Undo available')
          : pointText('在图中单击选点，垂直拖动修改。左右键逐点移动。', 'Click a point, drag vertically to edit, or move one point at a time with left and right keys.')
      }
    }
    caption.textContent = note
    draw()
  }

  function geometry() {
    if (!data || !img.complete || !img.naturalWidth) return
    const r = pad.getBoundingClientRect()
    if (!r.width || !r.height) return
    const scale = Math.min(r.width / img.naturalWidth, r.height / img.naturalHeight)
    const w = img.naturalWidth * scale,
      h = img.naturalHeight * scale
    const [l, b, aw, ah] = data.axes.box
    const left = (r.width - w) / 2 + l * w,
      top = (r.height - h) / 2 + (1 - b - ah) * h
    const width = aw * w,
      height = ah * h
    const [a, c] = data.axes.x,
      [d, f] = data.axes.y
    return {
      r,
      left,
      top,
      width,
      height,
      px: (x) => left + ((x - a) * width) / (c - a),
      py: (y) => top + ((f - y) * height) / (f - d),
      x: (pixel) => a + ((pixel - left) * (c - a)) / width,
    }
  }
  function coord(e) {
    const g = geometry()
    if (!g) return
    const px = e.clientX - g.r.left,
      py = e.clientY - g.r.top
    return {
      x: g.x(px),
      height: Math.round(g.height),
      inside: px >= g.left && px <= g.left + g.width && py >= g.top && py <= g.top + g.height,
    }
  }
  function draw() {
    const g = geometry()
    if (!g || !selected) return
    const ratio = window.devicePixelRatio || 1
    const ctx = pad.getContext('2d')
    pad.width = Math.round(g.r.width * ratio)
    pad.height = Math.round(g.r.height * ratio)
    ctx.scale(ratio, ratio)
    const { left, top, width, height, px, py } = g
    ctx.beginPath()
    ctx.rect(left, top, width, height)
    ctx.clip()
    function line(x1, y1, x2, y2, color, wide = 1) {
      ctx.strokeStyle = color
      ctx.lineWidth = wide
      ctx.beginPath()
      ctx.moveTo(x1, y1)
      ctx.lineTo(x2, y2)
      ctx.stroke()
    }
    function dot(x, y, color) {
      ctx.beginPath()
      ctx.arc(x, y, 4.5, 0, Math.PI * 2)
      ctx.fillStyle = color
      ctx.fill()
      ctx.strokeStyle = '#fff'
      ctx.lineWidth = 1.5
      ctx.stroke()
    }
    if (cutting()) {
      const a = Number(field('start').value),
        b = Number(field('end').value)
      ctx.fillStyle = '#bf533126'
      if (a > 0) ctx.fillRect(left, top, px(a + 0.5) - left, height)
      if (b > 0) ctx.fillRect(px(data.count - b + 0.5), top, width, height)
    }
    const current = hover || selected
    const [x, y] = current.xy
    ctx.setLineDash([4, 3])
    line(px(x), top, px(x), top + height, '#007469')
    line(left, py(y), left + width, py(y), '#007469')
    ctx.setLineDash([])
    dot(px(x), py(y), '#007469')
    if (cutting()) return
    const replacement = moving?.preview ?? shown(candidate)
    if (!Number.isFinite(replacement)) return
    const x0 = px(selected.xy[0]),
      y0 = py(selected.xy[1])
    const y1 = py(replacement)
    if (Math.abs(y1 - y0) < 0.1) return
    for (const neighbor of [selected.previous, selected.following]) {
      if (neighbor) line(px(neighbor[0]), py(neighbor[1]), x0, y1, '#b44c26', 1.8)
    }
    ctx.setLineDash([3, 3])
    line(x0, y0, x0, y1, '#a34424', 1.2)
    ctx.setLineDash([])
    dot(x0, y0, '#007469')
    dot(x0, y1, '#b44c26')
  }
  async function lookup() {
    if (looking) return
    looking = true
    try {
      while (nextHover && !moving && data && isCurrent()) {
        const target = nextHover
        nextHover = null
        const ticket = pending
        const p = await api('pointSelection', { x: target.x, token: data.token })
        if (ticket === pending && !moving && data && isCurrent()) {
          hover = p
          refresh()
        }
      }
    } finally {
      looking = false
    }
  }
  pad.onpointermove = (e) => {
    if (!data) return
    if (moving) {
      if (moving.id !== e.pointerId || !moving.point || cutting()) return
      const [lo, hi] = data.axes.y
      const delta = Math.round(e.clientY - moving.y)
      const h = moving.height,
        bottom = Math.min(lo, hi),
        span = Math.abs(hi - lo)
      const pixel = Math.trunc(((moving.point.xy[1] - bottom) * h) / span) - Math.sign(hi - lo) * delta
      moving.preview = delta ? bottom + (span * Math.min(h, Math.max(0, pixel))) / h : moving.point.xy[1]
      hint.textContent =
        pointText(`第 ${moving.point.index} 点　`, `Point ${moving.point.index}　`) +
        fmt(moving.point.xy[1]) +
        ' → ' +
        fmt(moving.preview) +
        ' ' +
        unit(data.labels[1])
      draw()
      return
    }
    const p = coord(e)
    if (!p?.inside) return clearHover()
    nextHover = p
    guard(lookup)
  }
  function clearHover() {
    if (moving) return
    pending++
    hover = nextHover = null
    refresh()
  }
  pad.onpointerleave = clearHover
  pad.onpointerdown = (e) => {
    if (e.button !== 0 || moving || !isCurrent()) return
    const pos = coord(e)
    if (!pos?.inside) return
    pad.focus({ preventScroll: true })
    pad.setPointerCapture(e.pointerId)
    hover = nextHover = null
    pending++
    const item = { id: e.pointerId, x: pos.x, y: e.clientY, height: pos.height }
    moving = item
    apply.disabled = true
    const task = ++job
    guard(async () => {
      const result = await api('pointSelection', { x: item.x, token: data.token })
      if (task !== job || moving !== item || !isCurrent()) return
      item.point = result
      selected = result
      if (!cutting()) {
        field('index').value = result.index
        setValue(result.value)
      }
      draw()
    })
  }
  pad.onpointerup = (e) => {
    if (!moving || moving.id !== e.pointerId) return
    const source = moving
    moving = null
    const delta = Math.round(e.clientY - source.y)
    const drag = !cutting() && delta !== 0 ? { height: source.height, delta } : {}
    return choose({ x: source.x, ...drag })
  }
  pad.onpointercancel = pad.onlostpointercapture = () => {
    if (!moving) return
    moving = null
    job++
    if (selected) selectPoint(selected)
  }
  pad.onkeydown = (e) => {
    if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return
    e.preventDefault()
    guard(() => step(e.key === 'ArrowRight' ? 1 : -1))
  }
  img.onload = draw
  const observer = new ResizeObserver(draw)
  observer.observe(stage)
  $('box').addEventListener(
    'close',
    () => {
      observer.disconnect()
      closeView()
    },
    { once: true },
  )
  function readIndex() {
    if (indexTimer === null || !isCurrent()) return
    clearTimeout(indexTimer)
    indexTimer = null
    const idx = Number(field('index').value)
    if (data) guard(() => moveTo(idx))
    else if (Number.isSafeInteger(idx) && idx >= 1) render(idx)
    else error(pointText('点序号应为正整数', 'Point index must be a positive integer'))
  }
  args.addEventListener('input', (e) => {
    if (root.hidden) return
    if (e.target === field('index')) {
      apply.disabled = true
      field('value').disabled = true
      job++
      clearTimeout(indexTimer)
      indexTimer = setTimeout(readIndex, 200)
      return
    }
    if (e.target === field('value') && data) {
      const t = e.target.value.trim()
      candidate = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i.test(t)
        ? Number(t) / data.gain - data.offset
        : NaN
      e.target.title = Number.isFinite(candidate)
        ? String(candidate) + ' ' + data.unit + pointText(' · 文件单位', ' · File units')
        : ''
    }
    refresh()
  })
  args.addEventListener('change', (e) => {
    if (e.target === field('index')) readIndex()
  })
  args.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && e.target === field('index')) readIndex()
  })
  trace.onchange = () => render(1)
  part.onchange = () => render(1, Number(part.value))
  return {
    update,
    stamp(change) {
      if (root.hidden) return
      if (!data || !selected || apply.disabled) throw Error(pointText('请先确认预览中的修改', 'Confirm the previewed modification first'))
      if (change.op === 'replace') {
        Object.assign(change, {
          value: String(candidate),
          before: selected.value,
          kind: data.kind,
          x: selected.x,
          trace: data.names[data.trace],
          segment: data.part,
          unit: data.unit,
        })
      }
    },
  }
}
