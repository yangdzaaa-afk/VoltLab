'use strict'
// All changes in the dialog are local until Apply. Points are never overwritten.
const circuits = (() => {
  const clone = (o) => JSON.parse(JSON.stringify(o))
  const views = {
    nyquist: 'Nyquist',
    bode: 'Bode · 幅值',
    phase: 'Bode · 负相位',
    residual: '残差 / Ω',
    relative: '相对残差 / %',
  }
  const ns = 'http://www.w3.org/2000/svg'
  const svg = (tag, attrs = {}, txt = '') => {
    const n = document.createElementNS(ns, tag)
    for (const [key, value] of Object.entries(attrs)) n.setAttribute(key, value)
    if (txt !== '') n.textContent = txt
    return n
  }
  const fill = (n, rows) => n.replaceChildren(...rows.map(([v, l]) => new Option(l, v)))
  const id = () => ($('ezData').value === '' ? null : +$('ezData').value)
  const fmt = (x, n = 6) => {
    if (x == null) return '—'
    if (x && (Math.abs(x) < 1e-3 || Math.abs(x) >= 1e5))
      return Number(x.toPrecision(Math.min(4, n)))
        .toExponential()
        .replace('e+', 'e')
    return Number(x.toPrecision(n)).toString()
  }
  const statusEz = (s, error = false) => {
    text('ezStatus', s)
    $('ezStatus').classList.toggle('error', error)
  }
  const safe =
    (fn) =>
    async (...args) => {
      try {
        await fn(...args)
      } catch (e) {
        statusEz(e.message, true)
      }
    }
  const on = (key, fn) => ($('ez' + key).onclick = safe(fn))
  let catalog,
    active,
    draft,
    index = 0,
    past = [],
    future = [],
    pending = null,
    drag = null,
    serial = 0,
    timer,
    working = false
  let lastKey = 'rc',
    lastGrid = { high: '100000', low: '0.01', density: '12' },
    loaded = false
  function model() {
    return draft.model
  }
  function parts() {
    return model().elements
  }
  function sel() {
    return parts()[index]
  }
  function grid() {
    return { high: $('ezMax').value, low: $('ezMin').value, density: $('ezDensity').value }
  }
  function options() {
    return {
      ...draft,
      view: $('ezView').value,
      weight: $('ezWeight').value,
      low: $('ezLow').value,
      high: $('ezHigh').value,
      skip: $('ezSkip').value,
      starts: +$('ezStarts').value,
      limit: $('ezLimit').value,
    }
  }
  function state() {
    return clone({ draft: options(), index, lastKey })
  }
  function remember(before = state()) {
    past.push(before)
    if (past.length > 80) past.shift()
    future = []
    redrawButtons()
  }
  function redrawButtons() {
    $('ezUndo').disabled = !past.length
    $('ezRedo').disabled = !future.length
    $('ezRemove').disabled = parts().length < 2
    $('ezPreset').value = lastKey
    $('ezLaw').value = model().law
    $('ezEstimate').disabled =
      id() == null || !lastKey || !['rc', 'rq', 'rw', 'rqw', 'ind', 'short', 'long'].includes(lastKey)
  }
  function undo(rev = false) {
    const a = rev ? future : past,
      b = rev ? past : future
    if (!a.length || working) return
    b.push(state())
    const s = a.pop()
    draft = s.draft
    index = s.index
    lastKey = s.lastKey
    fields()
    redraw()
  }
  function update(fn, structure = false) {
    remember()
    fn()
    if (structure) lastKey = ''
    redraw()
  }
  function make(kind, a, b) {
    let num = 1
    while (parts().some((e) => e.name.toLowerCase() === (kind + num).toLowerCase())) num++
    const pars = catalog.kinds[kind][1]
    return {
      kind,
      name: kind + num,
      a,
      b,
      values: pars.map((p) => p[2]),
      lower: pars.map((p) => p[3]),
      upper: pars.map((p) => p[4]),
      fixed: pars.map(() => false),
    }
  }
  function newNode() {
    for (let n = 2; n <= 99; n++) if (!parts().some((e) => e.a === n || e.b === n)) return n
    throw Error('节点编号用尽')
  }
  function add(series) {
    if (parts().length >= 24) throw Error('最多 24 个元件')
    update(() => {
      const e = sel(),
        a = series ? newNode() : e.a
      const n = make($('ezNew').value, a, e.b)
      if (series) e.b = a
      parts().splice(++index, 0, n)
      arrange()
    }, true)
  }
  function remove() {
    if (parts().length < 2) return
    update(() => {
      const [e] = parts().splice(index, 1)
      // Splice a serial branch. Removing a parallel branch leaves its node pair intact.
      const degree = (n) => parts().filter((v) => [v.a, v.b].includes(n)).length
      if (!parts().some((v) => [v.a, v.b].includes(e.a) && [v.a, v.b].includes(e.b))) {
        const pair =
          e.b > 1 && degree(e.b) === 1 ? [e.b, e.a] : e.a > 1 && degree(e.a) === 1 ? [e.a, e.b] : null
        if (pair)
          for (const v of parts())
            for (const side of ['a', 'b']) if (v[side] === pair[0]) v[side] = pair[1]
      }
      index = Math.min(index, parts().length - 1)
      arrange()
    }, true)
  }
  function arrange() {
    for (const e of parts()) delete e.pos
  }
  function layout() {
    const dist = { 1: 0 }
    for (const _ of parts())
      for (const { a, b } of parts())
        for (const [l, r] of [
          [a, b],
          [b, a],
        ]) {
          if (dist[l] != null && r !== 1 && l !== 0) dist[r] = Math.min(dist[r] ?? 100, dist[l] + 1)
        }
    const columns = {}
    parts().forEach(({ a, b }, i) => {
      const left = Math.min(dist[a] ?? 28, dist[b] ?? 28)
      ;(columns[left] ??= []).push(i)
    })
    const groups = Object.values(columns)
    const auto = []
    groups.forEach((ids, col) =>
      ids.forEach((i, row) => {
        const e = parts()[i]
        const p = e.pos
          ? [e.pos[0] * 0.084, e.pos[1] * 0.032]
          : [73 + ((col + 0.5) * 694) / groups.length, 25 + ((row + 0.5) * 270) / ids.length]
        auto[i] = [Math.max(64, Math.min(776, p[0])), Math.max(35, Math.min(285, p[1]))]
      }),
    )
    return auto
  }
  let placing = false
  async function positionCircuit(mode = null, direction = null) {
    if (working || drag || placing || !$('eisBox').open) return
    if (mode === 'auto') {
      if (parts().some((e) => e.pos)) update(arrange)
      statusEz('已按拓扑自动排列。')
      return
    }
    const source = JSON.stringify(model()),
      request = clone(model())
    if (direction) {
      const shown = layout()
      request.elements.forEach((e, i) => {
        if (!e.pos) e.pos = [Math.round(shown[i][0] / 0.084), Math.round(shown[i][1] / 0.032)]
      })
    }
    placing = true
    try {
      const result = await api('eisLayout', { model: request, mode, direction })
      if (!$('eisBox').open || working || drag || JSON.stringify(model()) !== source) return
      if (!result.moved) {
        statusEz('整组已到画布边缘。可先选择自动排列。')
        return
      }
      const changed = parts().some(
        (e, i) => e.pos?.[0] !== result.positions[i][0] || e.pos?.[1] !== result.positions[i][1],
      )
      if (changed) {
        remember()
        pending = null
        parts().forEach((e, i) => (e.pos = result.positions[i]))
        diagram()
      }
      statusEz(
        direction
          ? '已平移元件和连线，拟合参数不变。'
          : '排列 ' +
              mode +
              (result.adapted
                ? ' · 已将越界元件移回画布。'
                : changed
                  ? ' · 连接和参数不变。'
                  : ' · 与当前布局一致。'),
      )
    } finally {
      placing = false
    }
  }
  function connect(i, side) {
    const h = { i, side }
    if (pending == null) {
      pending = h
      diagram()
      text('ezTip', '选择另一只引脚接线。再次点这只引脚取消。')
      return
    }
    const old = pending
    pending = null
    if (i === old.i) {
      diagram()
      tip()
      return
    }
    const e = parts()[i],
      target = parts()[old.i][old.side]
    if (e[side] === target) {
      diagram()
      tip()
      return
    }
    if (target === e[side === 'a' ? 'b' : 'a']) {
      diagram()
      tip()
      return statusEz('同一元件两端不能短接', true)
    }
    update(() => {
      e[side] = target
      index = i
    }, true)
  }
  function diagram() {
    const g = $('ezDiagram'),
      positions = layout(),
      groups = { 1: [[33, 160, 1]], 0: [[807, 160, -1]] }
    const paths = [],
      points = []
    const spread = Math.max(
      ...Object.values(positions).map(([x]) => positions.filter(([xx]) => Math.abs(xx - x) < 80).length),
    )
    let scale = Math.min(
      1.18,
      Math.max(0.32, 5 / spread),
      Math.max(0.4, 5 / Math.sqrt(parts().length * 2)),
    )
    // Keep labels, terminals and the pin targets visible on densely spaced layouts.
    positions.forEach(([x, y], i) => {
      scale = Math.min(scale, Math.max(0.42, (x - 46) / 53), Math.max(0.42, (794 - x) / 53), y / 44)
      for (const [u, v] of positions.slice(0, i)) {
        const room = Math.max(Math.abs(u - x) / 112, Math.abs(v - y) / 66)
        if (room > 0.18) scale = Math.min(scale, room)
      }
    })
    const width = 48 * scale
    parts().forEach((e, i) => {
      const [x, y] = positions[i]
      for (const [n, s] of [
        [e.a, -1],
        [e.b, 1],
      ])
        (groups[n] ??= []).push([x + s * width, y, s])
    })
    for (const [id, group] of Object.entries(groups)) {
      const left = group.filter((p) => p[2] > 0),
        right = group.filter((p) => p[2] < 0)
      const xs = group.map((p) => p[0]),
        ys = group.map((p) => p[1])
      const l = Math.max(...left.map((p) => p[0])),
        r = Math.min(...right.map((p) => p[0]))
      const junction =
        left.length && right.length
          ? (l + r) / 2
          : left.length
            ? Math.max(...xs) + 20
            : Math.min(...xs) - 20
      const x = Math.max(19, Math.min(821, junction))
      const ys0 = Math.min(...ys),
        ys1 = Math.max(...ys)
      const path =
        group.map(([a, b]) => 'M ' + a + ' ' + b + ' H ' + x).join(' ') +
        ' M ' +
        x +
        ' ' +
        ys0 +
        ' V ' +
        ys1
      paths.push(
        svg('path', {
          d: path,
          stroke: group.length > 1 ? '#6b8b94' : '#cd793c',
          'stroke-width': 2,
          fill: 'none',
        }),
      )
      if (group.length > 2)
        for (const y of new Set(ys)) points.push(svg('circle', { cx: x, cy: y, r: 3.5, fill: '#496574' }))
      points.push(svg('text', { x: x + 5, y: ys0 - 9, class: 'node' }, id))
    }
    for (const [x, label] of [
      [33, '1'],
      [807, '0'],
    ]) {
      points.push(
        svg('circle', { cx: x, cy: 160, r: 6, fill: '#213d4c' }),
        svg('text', { x, y: 187, 'text-anchor': 'middle' }, label),
      )
    }
    g.replaceChildren(...paths, ...points)
    parts().forEach((e, i) => {
      const [x, y] = positions[i]
      const node = svg('g', {
        transform: 'translate(' + x + ',' + y + ') scale(' + scale + ')',
        class: 'part' + (i === index ? ' selected' : ''),
        tabindex: 0,
        role: 'button',
        'aria-label': e.name + ' ' + e.kind,
      })
      const d = {
        R: 'M-48 0H-30L-24 -8 -15 8 -5 -8 5 8 15 -8 24 8 30 0H48',
        C: 'M-48 0H-5M-5 -15V15 M5 -15V15 M5 0H48',
        L: 'M-48 0H-28a7 9 0 0 1 14 0a7 9 0 0 1 14 0a7 9 0 0 1 14 0a7 9 0 0 1 14 0H48',
        Q: 'M-48 0H-2 M-13 -13L-2 0 -13 13 M2 -13L13 0 2 13 M13 0H48',
      }
      node.append(
        svg('title', {}, e.name + ' · ' + catalog.kinds[e.kind][0] + ' · ' + e.a + ' → ' + e.b),
        svg('rect', {
          x: -46,
          y: -21,
          width: 92,
          height: 42,
          rx: 7,
          fill: '#fff',
          stroke: '#b9cbd2',
          class: 'pad',
        }),
        svg('path', {
          d: d[e.kind] || 'M-48 0H-28 M28 0H48',
          stroke: 'currentColor',
          'stroke-width': 2,
          fill: 'none',
        }),
      )
      if (!d[e.kind])
        node.append(svg('text', { x: 0, y: 5, 'text-anchor': 'middle', class: 'symbol' }, e.kind))
      node.append(
        svg(
          'text',
          { x: 0, y: -27, 'text-anchor': 'middle' },
          e.name.length > 11 ? e.name.slice(0, 10) + '…' : e.name,
        ),
      )
      node.onpointerdown = (evt) => {
        if (evt.button !== 0 || placing) return
        drag = { i, p: positions[i], start: loc(evt), before: state(), moved: false }
        g.setPointerCapture(evt.pointerId)
        evt.preventDefault()
      }
      node.onkeydown = (evt) => {
        if (evt.key === 'Enter') choose(i)
      }
      for (const [side, s] of [
        ['a', -1],
        ['b', 1],
      ]) {
        const pin = svg('circle', {
          cx: s * 48,
          cy: 0,
          r: 6,
          class: 'pin' + (pending?.i === i && pending.side === side ? ' pending' : ''),
        })
        pin.onpointerdown = (evt) => evt.stopPropagation()
        pin.onclick = () => connect(i, side)
        node.append(pin)
      }
      g.append(node)
    })
  }
  function loc(evt) {
    const p = new DOMPoint(evt.clientX, evt.clientY).matrixTransform(
      $('ezDiagram').getScreenCTM().inverse(),
    )
    return [p.x, p.y]
  }
  function handleDrag(evt) {
    if (!drag) return
    const [x, y] = loc(evt).map((v, i) => v - drag.start[i])
    if (!drag.moved && Math.abs(x) + Math.abs(y) < 3) return
    drag.moved = true
    index = drag.i
    sel().pos = [
      Math.round(Math.max(65, Math.min(775, drag.p[0] + x)) / 0.084),
      Math.round(Math.max(40, Math.min(280, drag.p[1] + y)) / 0.032),
    ]
    diagram()
  }
  function endDrag() {
    if (!drag) return
    if (drag.moved) remember(drag.before)
    const i = drag.i
    drag = null
    choose(i)
  }
  function choose(i) {
    index = i
    pending = null
    identity()
    diagram()
    tip()
    for (const row of $('ezPars').children)
      row.classList.toggle('chosen', Number(row.dataset.index) === i)
    const activeRow = $('ezPars').querySelector('.chosen')
    activeRow?.scrollIntoView({ block: 'nearest' })
  }
  function identity() {
    const e = sel()
    $('ezName').value = e.name
    $('ezType').value = e.kind
    $('ezA').value = e.a
    $('ezB').value = e.b
  }
  function tip() {
    const e = sel()
    let t = '拖动元件整理位置。先选引脚，再点要改接的引脚。相同编号相连，端口为 1 和 0。'
    if (e.kind === 'CD')
      t =
        model().law === 'chi21'
          ? '21.02 的 CD 模长计算不含 τ，τ 只改变相位。'
          : 'CD 按帮助公式 Z = R / (1 + jωτ)ᵅ，模长和相位都随 τ 改变。'
    if (['FD', 'OFD', 'W'].includes(e.kind))
      t =
        'Y₀ 是导纳系数，单位 S·s½。' +
        (e.kind === 'FD'
          ? '有限层扩散的导纳含 tanh。'
          : e.kind === 'OFD'
            ? '开放有限层扩散的导纳含 coth。'
            : 'Warburg 阻抗 Z = 1 / (Y₀ √jω)。')
    text('ezTip', t)
  }
  function params() {
    $('ezPars').replaceChildren()
    parts().forEach((e, i) =>
      catalog.kinds[e.kind][1].forEach(([label, unit], j) => {
        const row = el('tr', '')
        row.dataset.index = i
        if (i === index) row.classList.add('chosen')
        row.onclick = () => {
          if (i !== index) choose(i)
        }
        row.title = e.name + ' · ' + catalog.kinds[e.kind][0]
        row.append(el('td', e.name), el('td', label + (unit ? ' / ' + unit : '')))
        for (const [k, title] of [
          ['values', '数值'],
          ['fixed', '固定'],
          ['lower', '下限'],
          ['upper', '上限'],
        ]) {
          const td = el('td', ''),
            input = el('input', '')
          input.setAttribute('aria-label', e.name + ' ' + label + ' ' + title)
          if (k === 'fixed') {
            input.type = 'checkbox'
            input.checked = e[k][j]
          } else {
            input.type = 'text'
            input.value = fmt(e[k][j], 6)
            input.title = String(e[k][j])
            input.onfocus = () => {
              input.value = String(e[k][j])
              input.select()
            }
            input.onblur = () => {
              input.value = fmt(e[k][j])
            }
          }
          input.onchange = safe(() => {
            const v = k === 'fixed' ? input.checked : Number(input.value)
            if (v === e[k][j]) return
            if (k !== 'fixed' && (!Number.isFinite(v) || v <= 0)) {
              input.value = fmt(e[k][j], 9)
              throw Error('参数应为正数，支持 1e-5 等写法')
            }
            remember()
            e[k][j] = v
            input.title = String(v)
            preview()
          })
          td.append(input)
          row.append(td)
        }
        row.append(el('td', '—'))
        $('ezPars').append(row)
      }),
    )
  }

  function redraw() {
    pending = null
    redrawButtons()
    identity()
    diagram()
    params()
    tip()
    preview()
  }
  function info(geom) {
    const node = $('ezInfo')
    node.replaceChildren()
    const d = geom.circuits?.[0]
    if (!d) {
      const gridSpec = grid()
      node.append(
        el('strong', '独立模拟'),
        el('span', '　' + gridSpec.high + ' → ' + gridSpec.low + ' Hz　·　不连接仪器'),
      )
      return
    }
    node.append(
      el('strong', geom.fitted ? '已拟合' : '模型对照'),
      el(
        'span',
        '　' +
          d.n +
          ' / ' +
          d.total +
          ' 点　·　RMSE ' +
          fmt(d.rmse, 5) +
          ' Ω　·　有效秩 ' +
          d.rank +
          '/' +
          d.free,
      ),
    )
    if (d.warning.length) {
      const alert = el('div', d.warning.join('　'))
      alert.className = 'warning'
      node.append(alert)
    }
    d.parameters.forEach((p, i) => ($('ezPars').children[i].lastChild.textContent = fmt(p.se, 4)))
  }
  function preview(delay = 135) {
    clearTimeout(timer)
    const token = ++serial
    if (working) return
    $('ezFit').disabled = true
    $('ezApply').disabled = true
    for (const row of $('ezPars').children) row.lastChild.textContent = '—'
    $('ezPlotImage').style.opacity = '.55'
    text('ezInfo', '正在计算…')
    timer = setTimeout(async () => {
      try {
        const data = await api('eisPreview', { id: id(), grid: grid(), circuit: options() })
        if (token !== serial || !$('eisBox').open) return
        $('ezPlotImage').src = 'data:image/svg+xml;base64,' + data[0]
        $('ezPlotImage').hidden = false
        $('ezEmpty').hidden = true
        $('ezPlotImage').style.opacity = ''
        info(data.at(-1))
        $('ezFit').disabled = false
        $('ezApply').disabled = false
        if ($('ezStatus').classList.contains('error')) statusEz('')
      } catch (e) {
        if (token !== serial) return
        $('ezPlotImage').hidden = true
        $('ezEmpty').hidden = false
        text('ezEmpty', '请检查输入')
        text('ezInfo', '')
        statusEz(e.message, true)
      }
    }, delay)
  }
  function fields() {
    const base = {
      low: '',
      high: '',
      skip: '',
      limit: 350,
      starts: 1,
      weight: 'modulus',
      view: 'nyquist',
    }
    for (const key in base) $('ez' + key[0].toUpperCase() + key.slice(1)).value = draft[key] ?? base[key]
  }
  function setData(reset) {
    const sim = id() == null,
      old = $('ezView').value
    fill($('ezView'), Object.entries(views).slice(0, sim ? 3 : 5))
    $('ezView').value = old && [...$('ezView').options].some((o) => o.value === old) ? old : 'nyquist'
    $('ezGrid').hidden = !sim
    $('ezFitPanel').hidden = sim
    $('ezFit').hidden = sim
    $('ezEstimate').hidden = sim
    text('ezApply', sim ? '生成模拟谱' : '应用至分析')
    if (reset) for (const key of ['ezLow', 'ezHigh', 'ezSkip']) $(key).value = ''
    text(
      'ezStatus',
      sim
        ? '模拟谱会加入文件列表，来源标记为模拟。'
        : '圆点为数据，实线为模型。排除点仅在图中标灰，原始数据保持不变。',
    )
    redrawButtons()
    preview()
  }
  function busy(value) {
    working = value
    $('ezStop').hidden = !value
    $('ezFit').hidden = value || id() == null
    $('ezApply').disabled = value
    $('eisBox').querySelector('.ezMain').inert = value
    $('eisBox').querySelector('.ezTop').inert = value
  }
  async function start() {
    if (id() == null || working) return
    ++serial
    clearTimeout(timer)
    busy(true)
    let changed = false
    statusEz('正在拟合…')
    try {
      const o = options()
      await api('eisStart', { id: id(), circuit: o })
      while (true) {
        await new Promise((resolve) => setTimeout(resolve, 100))
        const result = await api('eisPoll', {})
        if (result.active) {
          const p = result.progress
          if (p.count) {
            statusEz(
              '初值 ' +
                p.attempt +
                ' / ' +
                o.starts +
                '　·　求值 ' +
                p.count +
                ' 次　·　最小加权 RMS ' +
                fmt(p.best, 4) +
                '　·　' +
                result.elapsed.toFixed(1) +
                ' s',
            )
            ;[...$('ezPars').children].forEach(
              (r, i) => (r.children[2].firstChild.value = fmt(p.values[i], 6)),
            )
          }
          continue
        }
        if (result.cancelled) {
          statusEz('拟合已停止，保留原参数')
          return
        }
        if (result.error) throw Error(result.error)
        remember()
        draft = { ...o, model: result.result.model, match: result.result.match }
        changed = true
        statusEz(
          '拟合收敛　·　求值 ' +
            result.result.count +
            ' 次　·　' +
            result.elapsed.toFixed(2) +
            ' s　·　可撤销或切换到残差图检查',
        )
        return
      }
    } finally {
      busy(false)
      if (changed) redraw()
      else {
        params()
        $('ezApply').disabled = false
      }
    }
  }
  async function apply() {
    const o = options()
    const current = id()
    if (working) return
    if (current == null) {
      const data = await api('eisGenerate', { model: model(), grid: grid() })
      lastGrid = grid()
      active = clone(o)
      active.low = active.high = active.skip = ''
      delete active.match
      active.preset = lastKey
      close()
      $('options').reset()
      mode('raw')
      panel(false)
      drawFiles(...data, [])
      text('live', '模拟阻抗 · 非仪器采集')
      return
    }
    await api('eisValidate', o)
    active = clone(o)
    active.preset = lastKey
    close()
    panel(false)
    mode('circuit')
    selectFiles([current])
  }
  function close() {
    ++serial
    clearTimeout(timer)
    $('eisBox').close()
  }
  async function open() {
    if (playing) throw Error('回放中可切换阻抗视图，结束后可编辑电路和重新拟合')
    if (!loaded) {
      catalog = await api('eisCatalog')
      loaded = true
      const kinds = Object.entries(catalog.kinds).map(([k, [l]]) => [k, k + ' · ' + l])
      for (const key of ['ezType', 'ezNew']) fill($(key), kinds)
      fill($('ezPreset'), [
        ['', '自定电路'],
        ...Object.entries(catalog.presets).map(([k, [l]]) => [k, l]),
      ])
      fill($('ezWeight'), Object.entries(catalog.weights))
      fill($('ezLaw'), Object.entries(catalog.laws))
    }
    if (watching) await stop()
    lastKey = active?.preset ?? 'rc'
    draft = active ? clone(active) : { model: await api('eisValidate', { model: catalog.presets.rc[1] }) }
    const sources = files
      .map(([s, k, n], i) => (k === 'Z' ? [i, s + ' · ' + n + ' 点'] : null))
      .filter(Boolean)
    fill($('ezData'), [['', '模拟新谱'], ...sources])
    const current = checked().find((i) => files[i]?.[1] === 'Z')
    $('ezData').value = current ?? sources[0]?.[0] ?? ''
    fill($('ezView'), Object.entries(views))
    $('ezMax').value = lastGrid.high
    $('ezMin').value = lastGrid.low
    $('ezDensity').value = lastGrid.density
    index = 0
    past = []
    future = []
    pending = drag = null
    statusEz('')
    $('ezPlotImage').hidden = true
    $('ezEmpty').hidden = false
    text('ezEmpty', '正在计算…')
    $('eisBox').showModal()
    fields()
    setData(false)
    redraw()
  }
  function attach() {
    fill($('circuitView'), Object.entries(views))
    $('circuitView').onchange = () => {
      if (active) active.view = $('circuitView').value
    }
    bind('circuits', open)
    bind('editCircuit', open)
    on('Close', close)
    $('eisBox').oncancel = (evt) => {
      evt.preventDefault()
      if (!working) close()
    }
    $('eisBox').onkeydown = (e) => {
      if (['INPUT', 'SELECT'].includes(e.target.tagName)) return
      if (e.altKey && ['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) {
        e.preventDefault()
        safe(() => positionCircuit(null, e.key.slice(5).toLowerCase()))()
        return
      }
      if (e.ctrlKey && ['z', 'y'].includes(e.key)) {
        e.preventDefault()
        undo(e.key === 'y')
      }
    }
    $('ezDiagram').onpointermove = handleDrag
    $('ezDiagram').onpointerup = $('ezDiagram').onpointercancel = endDrag
    on('Series', () => add(true))
    on('Parallel', () => add(false))
    on('Remove', remove)
    $('ezLayout').onchange = safe(async () => {
      const mode = $('ezLayout').value
      $('ezLayout').value = ''
      if (mode) await positionCircuit(mode)
    })
    for (const button of $('ezMove').querySelectorAll('button')) {
      button.onclick = safe(() => positionCircuit(null, button.dataset.move))
    }
    on('Undo', () => undo())
    on('Redo', () => undo(true))
    $('ezPreset').onchange = safe(async () => {
      const key = $('ezPreset').value
      if (!key) {
        lastKey = ''
        redrawButtons()
        return
      }
      const m = await api('eisValidate', { model: catalog.presets[key][1] })
      update(() => {
        index = 0
        lastKey = key
        draft.model = m
        delete draft.match
      })
    })
    $('ezData').onchange = () => setData(true)
    $('ezType').onchange = () =>
      update(() => {
        const old = sel(),
          e = make($('ezType').value, old.a, old.b)
        if (old.pos) e.pos = old.pos
        parts()[index] = e
      }, true)
    $('ezName').onchange = () =>
      update(() => {
        sel().name = $('ezName').value.trim()
      })
    for (const key of ['a', 'b']) {
      const input = $('ez' + key.toUpperCase())
      input.onchange = () =>
        update(() => {
          sel()[key] = Number(input.value)
        }, true)
    }
    $('ezLaw').onchange = () =>
      update(() => {
        model().law = $('ezLaw').value
      })
    for (const key of ['ezMax', 'ezMin', 'ezDensity', 'ezLow', 'ezHigh', 'ezSkip', 'ezWeight', 'ezView'])
      $(key).oninput = () => preview()
    on('Estimate', async () => {
      const m = await api('eisEstimate', { id: id(), preset: lastKey })
      update(() => {
        parts().forEach(
          (e, i) =>
            (e.values = e.values.map((x, j) =>
              e.fixed[j] ? x : Math.max(e.lower[j], Math.min(e.upper[j], m.elements[i].values[j])),
            )),
        )
      })
      statusEz('初值已更新，请核对范围和固定参数')
    })
    on('Open', async () => {
      const r = await api('eisOpen')
      if (!r) return
      update(() => {
        draft.model = r.model
        delete draft.match
        index = 0
      }, true)
      statusEz('已打开 ' + r.name)
    })
    for (const [key, format] of [
      ['Save', 'json'],
      ['Imp', 'imp'],
    ])
      on(key, async () => {
        if (format === 'imp' && parts().some((e) => e.kind === 'CD') && model().law !== 'chi21') {
          if (!confirm('CHI 21.02 会按旧版约定计算 CD，结果可能改变。要继续另存 IMP 吗？')) return
        }
        const r = await api('eisSave', { model: model(), format })
        statusEz(r + (format === 'imp' ? '　·　IMP 使用单精度，采用原厂上下限与数值约定。' : ''))
      })
    on('Fit', start)
    on('Apply', apply)
    on('Stop', async () => {
      await api('eisPoll', { stop: true })
      statusEz('正在停止…')
    })
  }
  function show(enabled) {
    $('circuitTools').hidden = !enabled || !active
    if (enabled && active) $('circuitView').value = active.view || 'nyquist'
  }
  function render(geometry) {
    const d = geometry.circuits[0]
    text('plotName', views[active?.view] || '阻抗谱')
    text('resultTitle', geometry.fitted ? '拟合结果' : '模型对照')
    for (const value of geometry.circuits) {
      const a = el('article', '')
      a.append(
        el('b', value.file),
        el('span', value.n + ' / ' + value.total + ' 点　·　有效秩 ' + value.rank + '/' + value.free),
      )
      const line = el('div', '')
      line.append(el('small', 'RMSE'), el('strong', fmt(value.rmse, 5) + ' Ω'))
      a.append(line)
      for (const warning of value.warning) {
        const t = el('span', warning)
        t.style.color = '#ae581b'
        a.append(t)
      }
      $('notes').append(a)
    }
    const t = el('table', ''),
      header = t.insertRow()
    for (const l of ['元件', '数值', geometry.fitted ? '标准误' : '单位']) header.append(el('th', l))
    for (const p of d.parameters) {
      const row = t.insertRow()
      row.title = p.name + ' · ' + p.label + ' ' + p.value + ' ' + p.unit
      row.insertCell().textContent = p.name + (p.kind === p.label ? '' : ' ' + p.label)
      row.insertCell().textContent = fmt(p.value, 5)
      row.insertCell().textContent = p.fixed ? '固定' : geometry.fitted ? fmt(p.se, 3) : p.unit
    }
    $('notes').append(t)
    text(
      'hint',
      geometry.fitted
        ? '点为数据，线为拟合值。Excel 中含参数、标准误与逐点残差。'
        : '模型对照 · 可打开等效电路继续拟合',
    )
  }
  return {
    attach,
    open,
    show,
    render,
    get: () => active,
    restore: (o) => {
      active = o ? clone(o) : null
    },
  }
})()
