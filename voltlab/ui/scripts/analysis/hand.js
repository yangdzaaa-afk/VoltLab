'use strict'
const hand = (() => {
  const layer = $('drawBase'),
    canvas = $('canvas')
  const bank = new Map(),
    shapes = { gaussian: '高斯峰', diffusion: '扩散峰', sigmoid: 'S 形波' }
  const list = () => JSON.parse($('manualData').value || '[]')
  const save = (data) => {
    $('manualData').value = JSON.stringify(data)
    schedule(0)
  }
  let drag = null,
    context = null,
    restoring = false,
    serial = 0
  const compact = (x) => +x.toPrecision(10)
  function remember() {
    if (!context) return
    const data = list()
    for (const [i, key] of context.keys.entries()) {
      const entries = data.filter((m) => m.trace === i)
      if (!entries.length) {
        bank.delete(key)
        continue
      }
      const segment =
        +$('manualCurve').value === i ? $('manualSegment').value : String(entries.at(-1).segment)
      bank.set(key, { entries, segment })
    }
  }
  function sync() {
    const ids = checked(),
      recipe = activeSteps()
    const key = JSON.stringify([ids, recipe])
    if (key !== context?.id || restoring) {
      const keys = ids.map((id) => (recipe.length ? key + ':' + id : 'signal:' + id))
      if (!restoring) {
        remember()
        const data = keys
          .flatMap((k, trace) => (bank.get(k)?.entries || []).map((t) => ({ ...t, trace })))
          .sort((a, b) => a.order - b.order)
        const trace = data.at(-1)?.trace || 0
        $('manualData').value = data.length ? JSON.stringify(data) : ''
        $('manualCurve').value = String(trace)
        $('manualSegment').value = bank.get(keys[trace])?.segment || '1'
      } else if (restoring === true) {
        const data = list()
        for (const t of data) t.order = ++serial
        $('manualData').value = data.length ? JSON.stringify(data) : ''
      }
      const target = $('handTarget')
      target.replaceChildren()
      for (const [i, id] of ids.entries()) target.add(new Option(i + 1 + ' · ' + files[id][0], i))
      target.value = $('manualCurve').value || '0'
      context = { id: key, keys }
      restoring = false
    }
    $('manualSegment').parentElement.hidden = activeKind !== 'E'
    if (activeKind !== 'E') $('manualSegment').value = '1'
    const empty = !list().length
    $('handUndo').disabled = $('handEdit').disabled = empty
  }
  function render(d, colors) {
    const title = activeKind === 'E' ? '第 ' + $('manualSegment').value + ' 段 / ' + d.count : '计时电流'
    text('plotName', '手动画线 · ' + title)
    text('resultTitle', '手动标注 · ' + d.results.length)
    const k = $('handShape').value
    const tip = {
      gaussian: '从峰前拖到峰后，连线为基线。只积峰方向的面积。',
      diffusion: '从峰前沿基线方向拖过峰顶，只积至峰顶。',
      sigmoid: '在波前与平台各拖出一条线，以两线间距量波高。',
    }
    text('measureNote', tip[k] + ' 端点取鼠标坐标。' + (k === 'sigmoid' ? '' : '空心圆为前半高点。'))
    $('measureNote').classList.toggle('pending', !!axes.warning && d.results.length > 0)
    text(
      'readout',
      axes.warning || title + '　·　' + d.results.length + ' 个标注　·　' + d.axis + '　/　' + d.unit,
    )
    const annotations = list()
    let changed = false
    for (const [i, result] of d.results.entries()) {
      if (annotations[i] && result.through && annotations[i].through !== result.through) {
        annotations[i].through = result.through
        changed = true
      }
      if (result.details && result.short) {
        const row = $('files').children[checked()[result.trace]]
        const quick = el('div', '')
        quick.className = 'quickValues'
        quick.append(el('span', result.short))
        row?.querySelector('button')?.append(quick)
      }

      const box = el('article', '')
      box.style.setProperty('--series', colors[result.trace])
      box.append(el('b', result.title))
      if (result.error) box.append(el('p', result.error))
      for (const line of result.details || []) {
        const [key, val] = line.split('  ')
        if (!val) {
          box.append(el('p', line))
          continue
        }
        const row = el('div', '')
        row.append(el('small', key), el('strong', val))
        box.append(row)
      }
      $('notes').append(box)
    }
    if (changed) $('manualData').value = JSON.stringify(annotations)
  }
  function leave() {
    // The hidden manualData field still belongs to the old curves until the form resets.
    remember()
    context = null
    restoring = false
    cancel()
  }
  function restore() {
    leave()
    restoring = true
  }
  function clear() {
    bank.clear()
    context = null
    restoring = false
    cancel()
  }
  function cancel() {
    if (!drag) return
    const id = drag.id
    drag = null
    layer.toggleAttribute('hidden', true)
    if (canvas.hasPointerCapture(id)) canvas.releasePointerCapture(id)
  }
  function position(e) {
    const { left, top, x0, y0, w, h, axes: g } = drag
    const x = Math.max(0, Math.min(w, e.clientX - left - x0))
    const y = Math.max(0, Math.min(h, e.clientY - top - y0))
    return {
      x: x + x0,
      y: y + y0,
      u: g.x[0] + (x / w) * (g.x[1] - g.x[0]),
      v: g.y[1] - (y / h) * (g.y[1] - g.y[0]),
    }
  }
  function down(e) {
    if (
      e.button !== 0 ||
      drag ||
      view !== 'curve' ||
      $('mode').value !== 'manual' ||
      !axes?.hand ||
      plotNav.busy() ||
      $('plot').classList.contains('pending')
    )
      return
    const rect = plotNav.frame(e)
    if (!rect?.inside) return
    e.preventDefault()
    drag = { ...rect, id: e.pointerId, rev: revision, axes }
    drag.from = position(e)
    canvas.setPointerCapture(e.pointerId)
    layer.toggleAttribute('hidden', false)
    $('cursor').hidden = true
    move(e)
  }
  function move(e) {
    if (!drag || e.pointerId !== drag.id) return
    if (drag.rev !== revision) return cancel()
    const { from: a, axes: g } = drag,
      b = position(e)
    const [line, c, d] = layer.children
    for (const [key, v] of Object.entries({ x1: a.x, y1: a.y, x2: b.x, y2: b.y }))
      line.setAttribute(key, v)
    for (const [circle, p] of [
      [c, a],
      [d, b],
    ]) {
      circle.setAttribute('cx', p.x)
      circle.setAttribute('cy', p.y)
    }
    const label = (p) => +p.u.toPrecision(5) + ' , ' + +p.v.toPrecision(5)
    text(
      'readout',
      '( ' + label(a) + ' )   →   ( ' + label(b) + ' )　' + g.hand.axis + '  /  ' + g.hand.unit,
    )
  }
  function up(e) {
    if (!drag || drag.id !== e.pointerId) return
    const { axes: g, from: a, rev } = drag,
      b = position(e)
    cancel()
    if (rev !== revision) return
    if (Math.abs(b.x - a.x) < 4) {
      text('readout', '请按住左键画出一条基线')
      return
    }
    const { shift, gain } = g.hand
    const line = [a.u - shift, a.v * gain, b.u - shift, b.v * gain].map(compact)
    const trace = +$('manualCurve').value,
      segment = +$('manualSegment').value,
      shape = $('handShape').value
    const data = list()
    const pending = data.findLast(
      (t) => t.shape === 'sigmoid' && t.trace === trace && t.segment === segment && t.lines.length === 1,
    )
    if (shape === 'sigmoid' && pending) pending.lines.push(line)
    else {
      if (data.length >= 120) {
        status('每张图最多 120 项标注', true)
        return
      }
      data.push({ trace, segment, shape, lines: [line], order: ++serial })
    }
    save(data)
  }
  function undo() {
    const data = list(),
      last = data.at(-1)
    if (!last) return
    if (last.lines.length > 1) {
      last.lines.pop()
      delete last.through
    } else data.pop()
    save(data)
  }
  function edit() {
    if (!axes?.hand) throw Error('图形生成后可以编辑端点')
    const { shift, gain, unit, axis } = axes.hand,
      data = list()
    const box = el('div', '')
    box.id = 'handList'
    const fields = []
    for (const [i, t] of data.entries()) {
      const item = el('article', ''),
        head = el('div', '')
      const source = files[checked()[t.trace]][0]
      head.append(el('b', i + 1 + ' · ' + source + ' · 第 ' + t.segment + ' 段 · ' + shapes[t.shape]))
      const drop = btn('移除', () => {
        item.hidden = true
        t.remove = true
      })
      head.append(drop)
      item.append(head)
      for (const [j, line] of t.lines.entries()) {
        const row = el('div', '')
        row.append(el('span', '线 ' + (j + 1)))
        for (const [k, n] of line.entries()) {
          const input = el('input', '')
          input.value = compact(k % 2 ? n / gain : n + shift)
          const label = el('label', ['起点 X', '起点 Y', '终点 X', '终点 Y'][k])
          label.append(input)
          row.append(label)
          fields.push(() => {
            if (t.remove || (input.value === input.defaultValue && input.value !== '')) return
            if (!input.value.trim() || !Number.isFinite(+input.value)) throw Error('请填写有效坐标')
            delete t.through
            line[k] = compact(k % 2 ? +input.value * gain : +input.value - shift)
          })
          input.defaultValue = input.value
        }
        item.append(row)
      }
      box.append(item)
    }
    const apply = btn('应用标注', () => {
      for (const read of fields) read()
      $('box').close()
      save(data.filter((t) => !t.remove))
    })
    apply.className = 'primary'
    dialog('基线端点', [
      el('p', 'X · ' + axis + '　　Y · ' + unit + '　　坐标按图上单位填写。移除后点应用才生效。'),
      box,
      apply,
    ])
  }
  function attach() {
    $('handTarget').oninput = (e) => {
      $('manualCurve').value = e.target.value
      $('manualSegment').value = '1'
    }
    canvas.addEventListener('pointerdown', down)
    canvas.addEventListener('pointermove', move)
    canvas.addEventListener('pointerup', up)
    for (const k of ['lostpointercapture', 'pointercancel']) canvas.addEventListener(k, cancel)
    window.addEventListener('resize', cancel)
    document.addEventListener(
      'keydown',
      (e) => {
        if (drag && e.key === 'Escape') {
          cancel()
          e.preventDefault()
        }
      },
      true,
    )
    bind('handUndo', undo)
    bind('handEdit', edit)
  }
  function project() {
    remember()
    return [...bank]
  }
  function loadProject(layers) {
    clear()
    for (const [key, value] of layers) {
      bank.set(key, value)
      for (const entry of value.entries) serial = Math.max(serial, entry.order || 0)
    }
    restoring = 'project'
  }
  return { project, loadProject, attach, clear, leave, restore, sync, render, busy: () => !!drag }
})()
