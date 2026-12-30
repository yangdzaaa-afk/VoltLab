'use strict'

const noteText = (zh, en) =>
  typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)
// Each layer belongs to one selection, analysis and reference calibration.
// Store display coordinates and a fractional label offset, never screen pixels.
const chartNotes = (() => {
  const canvas = $('canvas'),
    guide = $('noteGuide'),
    entries = new Map()
  let context = '',
    layer = null,
    incoming,
    drag = null,
    undo = []
  const clamp = (x) => Math.max(0, Math.min(1, x))
  const items = () => layer?.items || []
  const settings = () => (view === 'curve' && items().length ? { annotations: layer } : {})
  const usable = () =>
    view === 'curve' &&
    axes?.labels &&
    $('plot').hasAttribute('src') &&
    !$('plot').classList.contains('pending')
  const number = (x) => +x.toPrecision(6)
  function scope(p = payload()) {
    if (view !== 'curve' || !p.ids.length) return ''
    const { ids, o } = p
    const { paper, limit, conditionsFrom, ...analysis } = o
    return JSON.stringify([ids, analysis, paper.unit, paper.chargeUnit, paper.voltageUnit])
  }
  function sync() {
    $('annotate').hidden = $('noteManager').hidden = view !== 'curve'
    if (view !== 'curve') return
    const id = scope()
    if (incoming !== undefined) {
      entries.delete(id)
      if (incoming?.items?.length) entries.set(id, incoming)
      incoming = undefined
      context = ''
    }
    if (id !== context) {
      cancel()
      context = id
      layer = entries.get(id) || null
      undo = []
    }
    refresh()
  }
  function refresh() {
    const total = items().length
    text('noteManager', noteText('图中标注', 'Annotations') + (total ? ' · ' + total : ''))
    $('noteManager').disabled = !context
  }
  function apply(next, remember = true) {
    if (remember) {
      undo.push(layer)
      if (undo.length > 40) undo.shift()
    }
    layer = next
    if (next?.items?.length) entries.set(context, next)
    else entries.delete(context)
    refresh()
    schedule(0, true)
  }
  function change(index, mark) {
    const list = items().slice()
    if (mark) list[index] = mark
    else list.splice(index, 1)
    apply(list.length ? { labels: layer?.labels || axes.labels, items: list } : null)
  }
  function clear() {
    if (typeof anchorReview !== "undefined") anchorReview.reset()
    context = ''
    incoming = undefined
    entries.clear()
    undo = []
    layer = null
    cancel()
  }
  function restore(value) {
    if (typeof anchorReview !== "undefined") anchorReview.reset()
    incoming = value || null
  }
  function valid() {
    if (!usable()) throw Error(noteText('请等曲线更新完成', 'Wait for the curve to update'))
    if (axes.annotationsHidden) throw Error(noteText('当前坐标单位与标注不同，请恢复原单位或清除标注', 'The current axis units differ from the annotations. Restore the original units or clear annotations'))
  }
  function edit(mark, index, source = '') {
    valid()
    const owner = context,
      isNew = index === items().length
    if (isNew && index >= 32) throw Error(noteText('每幅图最多标注 32 处', 'At most 32 annotations per figure'))
    const field = el('input', ''),
      color = el('input', ''),
      size = el('input', '')
    const x = el('input', ''),
      y = el('input', '')
    field.setAttribute('aria-label', noteText('标注文字', 'Annotation text'))
    color.setAttribute('aria-label', noteText('标注颜色', 'Annotation color'))
    size.setAttribute('aria-label', noteText('字号', 'Font size'))
    x.setAttribute('aria-label', axes.labels[0])
    y.setAttribute('aria-label', axes.labels[1])
    field.id = 'noteText'
    field.maxLength = 60
    field.placeholder = noteText('例如  氧化峰  ·  0.73 V', 'e.g. Oxidation peak · 0.73 V')
    field.value = mark.text || ''
    color.type = 'color'
    color.value = mark.color || '#233849'
    color.id = 'noteColor'
    size.type = 'number'
    size.min = 10
    size.max = 32
    size.value = mark.size || 18
    size.id = 'noteSize'
    for (const [input, n, id] of [
      [x, mark.x, 'noteX'],
      [y, mark.y, 'noteY'],
    ]) {
      input.value = number(n)
      input.id = id
      input.inputMode = 'decimal'
      input.title = String(n)
    }
    const head = el('div', '')
    head.id = 'noteEditor'
    const pair = el('div', '')
    pair.className = 'noteFields'
    pair.append(line(axes.labels[0], x), line(axes.labels[1], y))
    const style = el('div', '')
    style.className = 'noteFields'
    style.append(line(noteText('字号 / pt', 'Font size / pt'), size), line(noteText('文字和箭头颜色', 'Text and arrow color'), color))
    const lead = el('input', '')
    lead.type = 'checkbox'
    lead.id = 'noteLeader'
    lead.checked = !!(mark.dx || mark.dy)
    const label = el('label', '')
    label.append(lead, document.createTextNode(noteText(' 用箭头指向坐标', ' Point to coordinates with an arrow')))
    const tools = el('div', '')
    tools.className = 'noteActions'
    function check() {
      if (owner !== context) throw Error(noteText('曲线已更换，请重新选择标注', 'The curve changed; select the annotation again'))
      valid()
    }
    const save = btn(isNew ? noteText('添加标注', 'Add annotation') : noteText('保存修改', 'Save changes'), () => {
      check()
      if (!field.value.trim()) throw Error(noteText('请填写标注文字', 'Enter annotation text'))
      if (!size.value || +size.value < 10 || +size.value > 32 || !size.checkValidity())
        throw Error(noteText('请输入 10–32 的整数字号', 'Enter an integer font size of 10–32'))
      for (const input of [x, y]) {
        const v = Number(input.value)
        if (
          !input.value.trim() ||
          !Number.isFinite(v) ||
          Math.abs(v) > 1e100 ||
          (input === x && axes.log && v <= 0)
        )
          throw Error(noteText('请核对标注坐标', 'Check annotation coordinates'))
      }
      const value = (node, n) => (node.value === String(number(n)) ? n : +node.value)
      const offset = mark.dx || mark.dy ? [mark.dx, mark.dy] : [0.15, 0.16]
      const [dx, dy] = lead.checked ? offset : [0, 0]
      $('box').close()
      const next = {
        text: field.value.trim(),
        x: value(x, mark.x),
        y: value(y, mark.y),
        dx,
        dy,
        color: color.value,
        size: +size.value,
      }
      if (mark.point && next.x === mark.x && next.y === mark.y) next.point = mark.point
      change(index, next)
    })
    save.id = 'noteSave'
    save.className = 'primary'
    if (!isNew) {
      const remove = btn(noteText('删除标注', 'Delete annotation'), () => {
        check()
        $('box').close()
        change(index, null)
      })
      remove.id = 'noteDelete'
      tools.append(remove)
    }
    tools.append(
      btn(noteText('取消', 'Cancel'), () => $('box').close()),
      save,
    )
    head.append(field, pair, style, label, tools)
    dialog(isNew ? noteText('添加图中标注', 'Add plot annotation') : noteText('编辑图中标注', 'Edit plot annotation'), [
      el('p', source || noteText('坐标按当前图中的单位填写。缩放时标注会跟随该位置。', 'Enter coordinates in current axis units. Annotations follow their data positions when zooming.')),
      head,
    ])
    field.onkeydown = (e) => {
      if (e.key === 'Enter' && !e.isComposing) {
        e.preventDefault()
        save.click()
      }
    }
    field.focus()
    field.select()
  }
  function manage() {
    if (!usable()) throw Error(noteText('请先在数据分析中选择曲线', 'Select a curve in Data Analysis first'))
    const owner = context
    const body = el('div', '')
    body.id = 'noteList'
    const hidden = axes.annotationsHidden
    const visible = new Set((axes.markBoxes || []).map((b) => b.index))
    for (const [index, mark] of items().entries()) {
      const row = btn('', () => {
        if (owner === context) edit(mark, index)
      })
      row.disabled = !!hidden
      const name = el('strong', mark.text)
      name.style.color = mark.color
      row.append(
        name,
        el(
          'span',
          number(mark.x) +
            ' , ' +
            number(mark.y) +
            (visible.has(index)
              ? ''
              : axes.waitingMarks?.includes(index)
                ? noteText(' · 采样点未匹配', ' · Sampling point unmatched')
                : noteText(' · 范围外', ' · Out of range')),
        ),
      )
      body.append(row)
    }
    const tools = el('div', '')
    tools.className = 'noteActions'
    const add = btn(noteText('在图中添加', 'Add on plot'), () => {
      valid()
      $('box').close()
      plotNav.tool('annotate')
      hint()
    })
    add.className = 'primary'
    add.disabled = !!hidden || items().length >= 32
    if (items().length)
      tools.append(
        btn(noteText('清空本图', 'Clear this plot'), () => {
          if (owner === context) {
            $('box').close()
            apply(null)
          }
        }),
      )
    if (undo.length)
      tools.append(
        btn(noteText('撤销标注操作', 'Undo annotation'), () => {
          if (owner === context) {
            $('box').close()
            apply(undo.pop(), false)
          }
        }),
      )
    const direct = btn(noteText('按坐标添加', 'Add by coordinates'), () => edit(coords(axes, 0.5, 0.5), items().length))
    direct.id = 'noteDirect'
    direct.disabled = add.disabled
    tools.append(direct, add)
    dialog(noteText('图中标注', 'Annotations'), [
      el(
        'p',
        hidden
          ? noteText('当前单位已经改变，原坐标的标注已隐藏。', 'The units changed; previous annotations are hidden.')
          : noteText('点图中位置添加文字，从数据点拖向空白处可添加箭头。选择下方一项可修改或删除。', 'Click to add text or drag from a data point to add an arrow. Select an item below to edit or delete it.'),
      ),
      body,
      tools,
    ])
  }
  function hint() {
    status(noteText('标注工具 · 单击添加文字，拖动添加箭头。点已有标注编辑，Esc 退出。', 'Annotation tool · Click for text, drag for an arrow. Click an annotation to edit; Esc exits.'))
  }
  function cancel() {
    if (!drag) return
    const { id } = drag
    drag = null
    guide.toggleAttribute('hidden', true)
    if (canvas.hasPointerCapture(id)) canvas.releasePointerCapture(id)
  }
  function down(e) {
    if (canvas.dataset.tool !== 'annotate' || e.button !== 0 || e.altKey || drag || !usable()) return
    const r = plotNav.frame(e)
    if (!r?.inside) return
    e.preventDefault()
    e.stopImmediatePropagation()
    if (axes.annotationsHidden) {
      status(noteText('单位已变化，原标注已隐藏，请打开图中标注核对', 'Units changed; previous annotations are hidden. Open annotations to review.'), true)
      return
    }
    const hit = [...(axes.markBoxes || [])]
      .reverse()
      .find((b) => Math.abs(r.x - b.x) * 2 <= b.w && Math.abs(r.y - b.y) * 2 <= b.h)
    drag = { ...r, hit, id: e.pointerId, rev: revision, geom: axes }
    canvas.setPointerCapture(e.pointerId)
    $('cursor').hidden = true
  }
  function move(e) {
    if (!drag || drag.id !== e.pointerId) return
    e.stopImmediatePropagation()
    if (drag.rev !== revision) return cancel()
    const { left, top, x0, y0, w, h, x, y, hit } = drag
    const u = clamp((e.clientX - left - x0) / w),
      v = clamp(1 - (e.clientY - top - y0) / h)
    drag.moved = Math.hypot((u - x) * w, (v - y) * h) > 6
    drag.to = [u, v]
    guide.toggleAttribute('hidden', !drag.moved)
    if (!drag.moved) return
    const a = hit?.u ?? x,
      b = hit?.v ?? y
    const line = guide.querySelector('line'),
      label = guide.querySelector('text')
    for (const [k, n] of Object.entries({
      x1: x0 + a * w,
      y1: y0 + (1 - b) * h,
      x2: x0 + u * w,
      y2: y0 + (1 - v) * h,
    }))
      line.setAttribute(k, n)
    const mark = items()[hit?.index]
    line.style.visibility = mark && !mark.dx && !mark.dy ? 'hidden' : 'visible'
    label.setAttribute('x', x0 + u * w)
    label.setAttribute('y', y0 + (1 - v) * h)
    label.textContent = mark?.text || noteText('文字', 'Text')
  }
  function coords(geom, u, v) {
    const [a, b] = geom.x,
      [c, d] = geom.y
    return { x: geom.log ? a * (b / a) ** u : a + (b - a) * u, y: c + (d - c) * v }
  }
  async function place(s) {
    const {
      geom,
      hit,
      x,
      y,
      to: [u, v],
      w,
      h,
      moved,
    } = s
    if (hit) {
      const mark = items()[hit.index]
      if (!moved) return edit(mark, hit.index)
      const next =
        mark.dx || mark.dy
          ? { dx: Math.min(1, Math.max(-1, u - hit.u)), dy: Math.min(1, Math.max(-1, v - hit.v)) }
          : coords(geom, u, v)
      const result = { ...mark, ...next }
      if (!mark.dx && !mark.dy) delete result.point
      return change(hit.index, result)
    }
    let mark = coords(geom, x, y),
      a = x,
      b = y,
      source = ''
    if ($('styleForm').elements.cursorMode.value === 'point') {
      const pt = await api('point', { x, y, w, h })
      if (revision !== s.rev) return
      if (pt) {
        mark = { x: pt[3], y: pt[4], point: [pt[1], pt[2]] }
        a = pt[5]
        b = pt[6]
        source = noteText(`已吸附曲线 ${pt[1]} 的第 ${pt[2]} 个点。坐标按图中单位保存。`, `Snapped to curve ${pt[1]}, point ${pt[2]}. Coordinates are saved in plot units.`)
      }
    }
    if (moved)
      Object.assign(mark, { dx: Math.max(-1, Math.min(1, u - a)), dy: Math.max(-1, Math.min(1, v - b)) })
    edit(mark, items().length, source)
  }
  function up(e) {
    if (!drag || drag.id !== e.pointerId) return
    move(e)
    if (!drag) return
    const s = drag
    cancel()
    guard(() => place(s))
  }
  function attach() {
    bind('noteManager', manage)
    bind('annotate', () => {
      if (canvas.dataset.tool === 'annotate') {
        plotNav.tool('')
        status(noteText('已退出标注', 'Annotation tool closed'))
        return
      }
      valid()
      plotNav.tool('annotate')
      hint()
    })
    canvas.addEventListener('pointerdown', down, true)
    canvas.addEventListener('pointermove', move, true)
    canvas.addEventListener('pointerup', up, true)
    canvas.addEventListener('pointercancel', cancel)
    canvas.addEventListener('lostpointercapture', cancel)
    window.addEventListener('resize', cancel)
  }
  // A conversion may carry verified sampling anchors to the new scope.
  // Free coordinates, stale sampling coordinates and any excess marks remain
  // in their original layer; there is no physical mapping for them.
  function migrate(source, change, p) {
    const previous = entries.get(source), target = scope(p), existing = entries.get(target)
    if (!previous || !change?.moved?.length || source === target) return null
    if (existing && JSON.stringify(existing.labels) !== JSON.stringify(change.labels)) return null
    const current = existing?.items || []
    const moved = change.moved.slice(0, Math.max(0, 32 - current.length))
    if (!moved.length) return null
    const remove = new Set(moved.map(m => m.index))
    const next = { labels: change.labels, items: [...current, ...moved.map(m => m.mark)] }
    const retained = previous.items.filter((_, i) => !remove.has(i))
    return {
      layer: next,
      commit() {
        if (target !== context || entries.get(source) !== previous) return
        if (retained.length) entries.set(source, { labels: previous.labels, items: retained })
        else entries.delete(source)
        layer = next
        entries.set(target, next)
        undo = []
        refresh()
      },
    }
  }
  function loadProject(layers) {
    clear()
    for (const [key, value] of layers) entries.set(key, value)
  }
  return {
    project: () => [...entries],
    key: () => context,
    forKey: key => entries.get(key),
    forPayload: p => entries.get(scope(p)),
    migrate,
    loadProject,
    sync,
    refreshLanguage: refresh,
    settings,
    restore,
    clear,
    cancel,
    attach,
    dragging: () => !!drag,
  }
})()
