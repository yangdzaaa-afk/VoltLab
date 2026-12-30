'use strict'

// Preview only. The recipe remains untouched until the normal Apply action.
function baselineBench(panel, journal, menu, args, apply, getStep, current = () => true) {
  const root = el('section', '')
  root.className = 'baselineBench'
  root.hidden = true
  panel.append(root)
  const toolbar = el('div', ''),
    views = el('div', ''),
    caption = el('div', ''),
    hint = el('p', '')
  toolbar.className = 'baselineToolbar'
  views.className = 'baselineViews'
  caption.className = 'baselineCaption'
  hint.className = 'baselineHint'
  hint.setAttribute('role', 'status')
  const trace = select([]),
    part = select([])
  trace.id = 'baselineTrace'
  part.id = 'baselinePart'
  trace.setAttribute('aria-label', '预览曲线')
  part.setAttribute('aria-label', '预览扫描段')
  toolbar.append(trace, part)
  const stage = el('div', ''),
    img = el('img', ''),
    pad = el('canvas', '')
  stage.className = 'baselineStage'
  img.alt = '所选扫描段的基线预览'
  pad.id = 'baselinePad'
  pad.setAttribute('aria-label', '横向拖动选择峰区，画线模式按鼠标方向取两个端点')
  stage.append(img, pad)
  const reset = btn('清空选区', () => {
    for (const name of ['ignore', 'left', 'right', 'startY', 'endY']) {
      const node = field(name)
      if (node) node.value = ''
    }
    view = 'compare'
    render(0)
  })
  reset.id = 'baselineReset'
  const controls = new Map()
  let view = 'compare',
    info = null,
    drag = null,
    ticket = 0,
    timer = null,
    shift = 0
  const field = (name) => args.querySelector('[name="' + name + '"]')
  const format = (v) => String(+v.toPrecision(7))
  for (const [key, label] of [
    ['compare', '原线与基线'],
    ['difference', '扣除后'],
    ['baseline', '仅基线'],
  ]) {
    const b = btn(label, () => {
      view = key
      render(0)
    })
    b.dataset.baseView = key
    controls.set(key, b)
    views.append(b)
  }
  views.append(reset)
  root.append(toolbar, views, stage, caption, hint)
  function setOptions(node, choices, value) {
    node.replaceChildren(...choices.map(([key, label]) => new Option(label, String(key))))
    node.value = String(value)
  }
  function update() {
    const on = ['baseline', 'line', 'drawLine'].includes(menu.value)
    root.hidden = !on
    panel.classList.toggle('previewing', on)
    journal.hidden = on
    view = 'compare'
    info = drag = null
    shift = 0
    trace.replaceChildren()
    part.replaceChildren()
    img.removeAttribute('src')
    reset.textContent = menu.value === 'baseline' ? '清空选区' : '清除画线'
    clearTimeout(timer)
    ticket++
    apply.disabled = on
    if (on) render(0)
  }
  function fail(message) {
    hint.textContent = message
    hint.classList.add('error')
    apply.disabled = true
  }
  function redraw(s) {
    info = s
    shift = s.shift
    const isFit = menu.value === 'baseline',
      isDraw = menu.value === 'drawLine'
    const all = field('segment')?.value === '0'
    const indices = Array.from({ length: s.segments }, (_, i) => [i + 1, '第 ' + (i + 1) + ' 段'])
    setOptions(
      trace,
      s.names.map((name, i) => [i, name]),
      s.trace,
    )
    setOptions(part, indices, s.part)
    part.hidden = s.segments === 1 || !all
    if (field('segment')) {
      setOptions(field('segment'), [[0, '全部段 · 逐段'], ...indices], all ? 0 : s.part)
      field('segment').parentElement.hidden = s.segments === 1
    }
    img.src = 'data:image/svg+xml;base64,' + s.svg
    pad.style.cursor = view === 'compare' ? 'crosshair' : 'default'
    for (const [k, b] of controls) {
      b.disabled = !s.ready && k !== 'compare'
      b.classList.toggle('active', k === view)
    }
    caption.replaceChildren()
    if (s.view === 'compare') {
      caption.append(el('span', '输入曲线'), el('span', '扣除量'))
      if (isFit) caption.append(el('span', '排除峰区'))
    }
    if (s.ready) {
      const count = isFit
        ? '参与拟合 ' + s.used + ' / ' + s.count + ' 点'
        : '作用 ' + s.used + ' / ' + s.count + ' 点'
      caption.append(el('b', count))
    } else caption.append(el('b', s.count + ' 个点'))
    hint.classList.remove('error')
    hint.textContent =
      view !== 'compare'
        ? '切回“原线与基线”可重新拖选。'
        : isFit
          ? '沿横轴拖动排除峰区，可连续拖选多处。圆点标出保留采样点。'
          : isDraw
            ? '从起点拖至终点，也可手填两端坐标。纵坐标按原始单位写入。'
            : '横向拖动指定两个位置，纵坐标自动取自曲线。'
    if (s.error) return fail(s.error)
    if (field('output').value === 'baseline' && !all && s.segments > 1) {
      return fail('单段仅导出基线时，请先提取该段。保留全部段可在左侧改选“全部段”。')
    }
    apply.disabled = !s.ready
  }
  function render(delay = 200) {
    if (root.hidden) return
    const rev = ++ticket
    info = null
    clearTimeout(timer)
    apply.disabled = true
    hint.classList.remove('error')
    hint.textContent = '正在更新预览…'
    drag = null
    timer = setTimeout(async () => {
      if (!root.isConnected || !$('box').open || rev !== ticket || !current()) return
      const req = payload()
      req.o.recipe = recipe.steps
      req.step = getStep()
      req.trace = +(trace.value || 0)
      req.part = +(part.value || 1)
      req.view = view
      try {
        const s = await api('baselinePreview', req)
        if (rev !== ticket || !root.isConnected || !current()) return
        if (!s.ready) view = 'compare'
        redraw(s)
      } catch (e) {
        if (rev !== ticket || !current()) return
        info = null
        img.removeAttribute('src')
        fail(e.message)
      }
    }, delay)
  }
  args.addEventListener('input', () => {
    view = 'compare'
    render()
  })
  trace.onchange = () => {
    part.value = '1'
    if (field('segment').value !== '0') field('segment').value = '1'
    render(0)
  }
  part.onchange = () => render(0)
  function coords(e) {
    const r = pad.getBoundingClientRect()
    const w = img.naturalWidth,
      h = img.naturalHeight
    const m = Math.min(r.width / w, r.height / h)
    const [l, b, aw, ah] = info.axes.box
    const x0 = (r.width - w * m) / 2 + l * w * m,
      y0 = (r.height - h * m) / 2 + (1 - b - ah) * h * m
    const x1 = x0 + aw * w * m,
      y1 = y0 + ah * h * m
    const sx = e.clientX - r.left,
      sy = e.clientY - r.top
    const clip = (v, a, c) => Math.max(a, Math.min(c, v))
    const px = clip(sx, x0, x1),
      py = clip(sy, y0, y1)
    const [a, c] = info.axes.x,
      [d, f] = info.axes.y
    const u = clip(a + ((c - a) * (px - x0)) / (x1 - x0), ...info.domain)
    return {
      px,
      py,
      inside: sx === px && sy === py,
      u,
      v: (f + ((d - f) * (py - y0)) / (y1 - y0)) / info.gain,
      y0,
      y1,
    }
  }
  function clear() {
    drag = null
    pad.getContext('2d').clearRect(0, 0, pad.width, pad.height)
  }
  pad.onpointerdown = (e) => {
    if (view !== 'compare' || !info || !img.complete || !img.naturalWidth || e.button !== 0) return
    const p = coords(e)
    if (!p.inside) return
    const box = pad.getBoundingClientRect()
    pad.width = Math.round(box.width)
    pad.height = Math.round(box.height)
    drag = { ...p, id: e.pointerId }
    pad.setPointerCapture(e.pointerId)
  }
  pad.onpointermove = (e) => {
    if (!drag || drag.id !== e.pointerId) return
    const ctx = pad.getContext('2d'),
      p = coords(e)
    ctx.clearRect(0, 0, pad.width, pad.height)
    ctx.strokeStyle = '#007267'
    ctx.lineWidth = 2
    if (menu.value === 'drawLine') {
      ctx.beginPath()
      ctx.moveTo(drag.px, drag.py)
      ctx.lineTo(p.px, field('scope').value === 'constant' ? drag.py : p.py)
      ctx.stroke()
    } else {
      ctx.fillStyle = '#e29b3c44'
      ctx.fillRect(drag.px, p.y0, p.px - drag.px, p.y1 - p.y0)
      ctx.strokeRect(drag.px, p.y0, p.px - drag.px, p.y1 - p.y0)
    }
    hint.textContent = format(drag.u) + ' → ' + format(p.u) + '　' + info.labels[0]
  }
  pad.onpointerup = (e) => {
    if (!drag || drag.id !== e.pointerId) return
    const a = drag,
      b = coords(e)
    clear()
    if (Math.abs(a.px - b.px) < 3) {
      render(0)
      return
    }
    const asInput = (v) => (info.domain.includes(v) ? String(v) : format(v))
    const u = asInput(a.u),
      v = asInput(b.u)
    if (menu.value === 'baseline') {
      const box = field('ignore')
      box.value = [box.value.trim(), u + ':' + v].filter(Boolean).join(', ')
    } else {
      field('left').value = u
      field('right').value = v
      if (menu.value === 'drawLine') {
        field('startY').value = format(a.v)
        field('endY').value = field('scope').value === 'constant' ? format(a.v) : format(b.v)
      }
    }
    render(0)
  }
  pad.onpointercancel = pad.onlostpointercapture = clear
  return {
    update,
    stamp(step) {
      if (!root.hidden) step.xShift = shift
    },
  }
}
