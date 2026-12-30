'use strict'

const navText = (zh, en) =>
  typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)
// Coordinates are normalized to the *axes*, not the full SVG, including on log scales.
const plotNav = (() => {
  const fields = ['xmin', 'xmax', 'xstep', 'ymin', 'ymax', 'ystep']
  const stacks = { wave: [], curve: [] },
    context = {},
    toolbar = $('viewTools'),
    canvas = $('canvas')
  let action = '',
    drag = null,
    buffer = null,
    bufferTime = 0
  const val = (k) => $('styleForm').elements.namedItem(k)
  const read = () => Object.fromEntries(fields.map((k) => [k, val(k).value]))
  const hasRange = () => fields.some((k) => val(k).value.trim() !== '')
  function key() {
    if (view === 'wave') return [tech, planDetails].join(':')
    const o = $('options').elements
    return JSON.stringify([
      checked(),
      $('mode').value,
      $('transform').value,
      $('relationship').value,
      o.basis.value,
      conditionScope.area().trim(),
      val('unit').value,
      val('chargeUnit').value,
      val('voltageUnit').value,
      activeSteps(),
    ])
  }
  function buttons() {
    $('previousRange').disabled = !stacks[view]?.length
    $('fullRange').disabled = !hasRange()
    for (const id of ['enlarge', 'translate', 'annotate']) {
      $(id).classList.toggle('selected', action === id)
      $(id).setAttribute('aria-pressed', String(action === id))
    }
  }
  function tool(name) {
    chartNotes.cancel()
    cancel()
    action = name
    canvas.dataset.tool = name
    buttons()
  }
  function restore() {
    delete context.curve
    stacks.curve = []
    buffer = null
    tool('')
  }
  function before() {
    const id = key()
    if (context[view] && context[view] !== id) {
      stacks[view] = []
      for (const k of ['xLabel', 'yLabel', 'chartTitle']) val(k).value = ''
      for (const k of fields) val(k).value = ''
      tool('')
    }
    context[view] = id
    buffer = null
    buttons()
  }
  function shown(geom, labels) {
    axes = geom
    axes.labels = labels
    appearanceUI.show(geom, labels)
    val('rangeX').value = labels[0]
    val('rangeY').value = labels[1]
    toolbar.hidden = false
    if (axes.rangeReset) {
      const reset = axes.rangeResetAxes || ['x', 'y']
      for (const k of [...fields, 'xLabel', 'yLabel']) {
        if (reset.includes(k[0])) val(k).value = ''
      }
      stacks[view] = []
    }
    buffer = null
    buttons()
  }
  function frame(e) {
    const img = $('plot')
    if (!axes?.box || !img.hasAttribute('src') || !img.naturalWidth || !img.naturalHeight) return
    const { left, top, width, height } = canvas.getBoundingClientRect()
    const scale = Math.min(width / img.naturalWidth, height / img.naturalHeight)
    const W = scale * img.naturalWidth,
      H = scale * img.naturalHeight
    const [u, v, du, dv] = axes.box
    const ix = (width - W) / 2, iy = (height - H) / 2
    const x0 = ix + u * W,
      y0 = iy + (1 - v - dv) * H,
      w = du * W,
      h = dv * H
    if (w < 1 || h < 1) return
    const px = e.clientX - left, py = e.clientY - top
    const x = (px - x0) / w,
      y = 1 - (py - y0) / h
    return { left, top, x0, y0, w, h, x, y,
      inImage: px >= ix && px <= ix + W && py >= iy && py <= iy + H,
      inside: x >= 0 && x <= 1 && y >= 0 && y <= 1 }
  }
  function remember() {
    stacks[view].push(read())
    if (stacks[view].length > 24) stacks[view].shift()
  }
  function apply(v) {
    for (const k of fields) val(k).value = v?.[k] ?? ''
    buttons()
    schedule(0, true)
  }
  function cancel() {
    if (!drag) return
    const { id } = drag
    drag = null
    $('zoomBox').hidden = true
    canvas.classList.remove('moving')
    if (canvas.hasPointerCapture(id)) canvas.releasePointerCapture(id)
  }
  const clamp = (t) => Math.min(1, Math.max(0, t))
  const convert = (range, t, log) =>
    log
      ? 10 ** (Math.log10(range[0]) + t * Math.log10(range[1] / range[0]))
      : range[0] + (range[1] - range[0]) * t
  function setRange(x, y, incremental = false) {
    const values = {}
    for (const [name, range] of Object.entries({ x, y })) {
      const [lo, hi] = range.map((n) => +n.toPrecision(12)).sort((a, b) => a - b)
      if (
        !(lo < hi) ||
        !Number.isFinite(hi - lo) ||
        (axes.log && name === 'x' && (lo <= 0 || hi / lo > 1e20)) ||
        hi - lo < 1e-9 * Math.max(Math.abs(lo), Math.abs(hi))
      ) {
        status(navText('已到可显示的缩放范围', 'Zoom limit reached'), true)
        return
      }
      values[name + 'min'] = lo
      values[name + 'max'] = hi
    }
    if (!incremental) remember()
    apply(values)
    return true
  }
  function down(e) {
    const use = e.button === 1 ? 'translate' : e.button === 0 ? (e.altKey ? 'translate' : action) : ''
    if (!use || use === 'annotate' || drag || $('plot').classList.contains('pending')) return
    const r = frame(e)
    if (!r?.inside) return
    e.stopImmediatePropagation()
    e.preventDefault()
    drag = { ...r, rev: revision, id: e.pointerId, use, axes }
    canvas.setPointerCapture(e.pointerId)
    canvas.classList.toggle('moving', use === 'translate')
    $('cursor').hidden = true
    move(e)
  }
  function move(e) {
    if (!drag || drag.id !== e.pointerId) return
    if (drag.rev !== revision) return cancel()
    const { left, top, x0, y0, x, y, w, h, use } = drag
    let u = (e.clientX - left - x0) / w,
      v = 1 - (e.clientY - top - y0) / h
    if (use === 'enlarge') {
      u = clamp(u)
      v = clamp(v)
    }
    const band = $('zoomBox')
    band.hidden = false
    const dx = u - x,
      dy = v - y
    const xs = use === 'translate' ? [-dx, 1 - dx] : [Math.min(x, u), Math.max(x, u)]
    const ys = use === 'translate' ? [-dy, 1 - dy] : [Math.min(y, v), Math.max(y, v)]
    Object.assign(band.style, {
      left: x0 + w * xs[0] + 'px',
      top: y0 + h * (1 - ys[1]) + 'px',
      width: w * (xs[1] - xs[0]) + 'px',
      height: h * (ys[1] - ys[0]) + 'px',
    })
    drag.valid =
      use === 'translate'
        ? Math.hypot(dx * w, dy * h) > 3
        : Math.min(Math.abs(dx * w), Math.abs(dy * h)) > 7
    drag.range = [
      xs.map((t) => convert(drag.axes.x, t, drag.axes.log)),
      ys.map((t) => convert(drag.axes.y, t, false)),
    ]
  }
  function up(e) {
    if (!drag || drag.id !== e.pointerId) return
    e.stopImmediatePropagation()
    move(e)
    if (!drag) return
    const { valid, use, range } = drag
    cancel()
    if (valid) {
      if (use === 'enlarge') tool('')
      setRange(...range)
    }
  }
  function scroll(e) {
    if (drag || chartNotes.dragging() || hand.busy() || !$('selection').hidden || !e.deltaY) return
    const r = frame(e)
    if (!r?.inside) return
    e.preventDefault()
    const now = performance.now()
    const next = buffer && now - bufferTime < 550
    const ranges = next ? buffer : axes
    const factor = Math.exp(Math.min(0.46, Math.max(-0.46, e.deltaY * (e.deltaMode ? 0.07 : 0.002))))
    const adjust = (key, t, lock) =>
      lock
        ? ranges[key]
        : [0, 1].map((v) => convert(ranges[key], t + (v - t) * factor, key === 'x' && axes.log))
    const x = adjust('x', r.x, e.shiftKey),
      y = adjust('y', r.y, e.ctrlKey)
    if (e.ctrlKey && e.shiftKey) return
    if (setRange(x, y, !!next)) {
      buffer = { x, y }
      bufferTime = now
    }
  }
  function refreshLanguage() {
    $('fullRange').title = navText('恢复全图 · 双击绘图区（图例与坐标轴除外）',
      'Reset view · Double-click the plotting area (except legend and axes)')
  }
  function attach() {
    bind('fullRange', () => {
      if (hasRange()) {
        remember()
        tool('')
        apply()
      }
    })
    bind('previousRange', () => {
      const old = stacks[view].pop()
      if (old) {
        tool('')
        apply(old)
      }
    })
    for (const id of ['enlarge', 'translate']) bind(id, () => tool(action === id ? '' : id))
    canvas.addEventListener('pointerdown', down, true)
    canvas.addEventListener('pointermove', move, true)
    canvas.addEventListener('pointerup', up, true)
    for (const name of ['pointercancel', 'lostpointercapture']) canvas.addEventListener(name, cancel)
    canvas.addEventListener('wheel', scroll, { passive: false })
    refreshLanguage()
    canvas.addEventListener('dblclick', (e) => {
      if (action === 'annotate' || e.button !== 0) return
      const r = frame(e)
      if (!r?.inImage) return
      const contains = (box) => box &&
        r.x >= box[0] && r.x <= box[0] + box[2] &&
        r.y >= box[1] && r.y <= box[1] + box[3]
      const editable = () => !drag && !chartNotes.dragging() && !hand.busy() &&
        !$('plot').classList.contains('pending') && $('selection').hidden
      if (contains(axes.legendBox)) {
        // Legend is inside the axes on ordinary research plots. Its own
        // editing gesture must not clear either axis's manual view.
        if (!axes.managed && !$('curveAppearance').disabled && editable()) {
          tool('')
          $('curveAppearance').click()
        }
        return
      }
      const axisTargets = []
      for (const [axis, hit] of Object.entries(axes.axisHits || {})) {
        // Axis strokes are infinitesimal in normalized coordinates; only
        // a narrow CSS-pixel tolerance across the actual bottom/left line.
        const line = hit.line, xAxis = axis === 'x'
        const lineHit = line && (xAxis
          ? r.x >= line[0] - 3 / r.w && r.x <= line[0] + line[2] + 3 / r.w &&
            Math.abs(r.y - line[1]) * r.h <= 3
          : r.y >= line[1] - 3 / r.h && r.y <= line[1] + line[3] + 3 / r.h &&
            Math.abs(r.x - line[0]) * r.w <= 3)
        const title = contains(hit.title)
        if (title || hit.ticks.some(contains) || lineHit) axisTargets.push({ axis, title })
      }
      if (axisTargets.length) {
        // At the intersection of both axes, do not guess which the user wants.
        if (axisTargets.length === 1 && editable()) {
          tool('')
          const target = axisTargets[0]
          appearanceUI.editAxis(target.axis, target.title)
        }
        return
      }
      if (r.inside) {
        tool('')
        $('fullRange').click()
      }
    })
    document.addEventListener(
      'keydown',
      (e) => {
        if (e.key === 'Escape' && (action || drag) && !document.querySelector('dialog[open]')) {
          tool('')
          e.preventDefault()
          e.stopImmediatePropagation()
        }
      },
      true,
    )
    window.addEventListener('resize', cancel)
    $('styleForm').addEventListener('change', buttons)
  }
  return {
    attach,
    refreshLanguage,
    restore,
    frame,
    before,
    shown,
    tool,
    hasRange,
    timeRange(first, last, dt, [ymin, ymax]) {
      if (!(dt > 0 && last >= first) || ![dt, first, last].every(Number.isFinite)) return
      tool('')
      remember()
      // Stop at the actual samples. Otherwise the line to the preceding step
      // would look like part of the selected segment.
      const margin = first === last ? dt * 0.35 : 0
      const rounded = (v) => +v.toPrecision(12)
      const seconds = (v) => {
        const simple = +v.toPrecision(7)
        return Math.abs(simple - v) <= dt * 0.0001 ? simple : rounded(v)
      }
      apply({
        xmin: seconds(first - margin),
        xmax: seconds(last + margin),
        ymin: rounded(ymin),
        ymax: rounded(ymax),
      })
    },
    dragging: () => !!drag || chartNotes.dragging(),
    busy: () => !!drag || !!action,
  }
})()
