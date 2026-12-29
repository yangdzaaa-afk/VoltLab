'use strict'

// A deliberately separate, bounded program for the built-in resistor. No sample
// potentials, pH corrections or offsets are inherited from the experiment form.
function stepProgramEditor(limits, reset) {
  const panel = el('section', '')
  panel.id = 'benchSteps'
  const interval = select(limits.intervals.map((n) => [String(n), n + ' ms']))
  interval.id = 'benchStepInterval'
  interval.value = '50'
  const cycles = select(Array.from({ length: limits.maxCycles }, (_, i) => [String(i + 1), (i + 1) + ' 轮']))
  cycles.id = 'benchStepCycles'
  cycles.value = '2'
  cycles.onchange = interval.onchange = reset
  const head = el('div', '')
  head.className = 'programTitle'
  const add = btn('＋ 加一段', () => {
    if (rows.length >= limits.maxSteps) return
    append(0, +interval.value * 10)
    render(rows.length - 1)
  })
  add.id = 'benchStepAdd'
  const heading = el('strong', '阶跃顺序')
  head.append(heading, add)
  const columns = el('div', '')
  columns.className = 'programRow programLabels'
  for (const label of ['段', '电位 / mV', '时长 / ms', '点数', '']) columns.append(el('span', label))
  const body = el('div', '')
  body.className = 'programBody'
  const preview = el('div', '')
  preview.className = 'programPreview'
  panel.append(head, columns, body, preview)
  const rows = []
  function numeric(value, min, max) {
    const node = el('input', '')
    node.type = 'number'
    node.min = String(min)
    node.max = String(max)
    node.step = '1'
    node.value = String(value)
    node.oninput = reset
    return node
  }
  function append(mv, ms) {
    const potential = numeric(mv, -limits.maxMv, limits.maxMv)
    const duration = numeric(ms, 1, limits.maxMs)
    const n = el('output', '')
    rows.push({ potential, duration, n })
  }
  function render(focus = -1) {
    body.replaceChildren()
    rows.forEach(({ potential, duration, n }, i) => {
      const row = el('div', '')
      row.className = 'programRow'
      const title = '第 ' + (i + 1) + ' 段'
      potential.id = 'benchStepMv' + i
      duration.id = 'benchStepMs' + i
      potential.setAttribute('aria-label', title + '电位，毫伏')
      duration.setAttribute('aria-label', title + '时长，毫秒')
      const action = (label, caption, run, disabled) => {
        const node = btn(label, run)
        node.setAttribute('aria-label', caption + title)
        node.title = caption + title
        node.dataset.limit = disabled ? '1' : ''
        node.disabled = disabled
        return node
      }
      const up = action('↑', '上移', () => {
        if (!i) return
        rows.splice(i - 1, 0, rows.splice(i, 1)[0])
        render(i - 1)
      }, !i)
      const down = action('↓', '下移', () => {
        if (i + 1 === rows.length) return
        rows.splice(i + 1, 0, rows.splice(i, 1)[0])
        render(i + 1)
      }, i === rows.length - 1)
      const remove = action('×', '删除', () => {
        if (rows.length < 2) return
        rows.splice(i, 1)
        render(Math.min(i, rows.length - 1))
      }, rows.length === 1)
      const actions = el('div', '')
      actions.append(up, down, remove)
      row.append(el('span', String(i + 1)), potential, duration, n, actions)
      body.append(row)
    })
    heading.textContent = '阶跃顺序　' + rows.length + ' / ' + limits.maxSteps
    if (focus >= 0) {
      const node = rows[focus].potential
      node.focus({ preventScroll: true })
      node.select()
      node.scrollIntoView({ block: 'nearest' })
    }
    if (panel.isConnected) reset()
  }

  // One cycle, with horizontal distances proportional to the actual time.
  function draw(levels, holds, total) {
    const svg = (tag, attrs, title = '') => {
      const s = document.createElementNS('http://www.w3.org/2000/svg', tag)
      for (const [k, v] of Object.entries(attrs)) s.setAttribute(k, v)
      s.textContent = title
      return s
    }
    const chart = svg('svg', { viewBox: '0 0 348 110', role: 'img', 'aria-label': '单轮设定电位，横轴时间，纵轴毫伏' })
    const y = (mv) => 48 - mv * 33 / limits.maxMv
    for (const mv of [limits.maxMv, 0, -limits.maxMv]) {
      chart.append(svg('line', { x1: 47, y1: y(mv), x2: 333, y2: y(mv), stroke: mv ? 'var(--line)' : '#afc4c0' }))
      chart.append(svg('text', { x: 40, y: y(mv) + 4, 'text-anchor': 'end' }, mv + (mv ? '' : ' mV')))
    }
    let t = 0, d = 'M47,48'
    for (let i = 0; i < levels.length; i++) {
      t += holds[i]
      d += ' V' + y(levels[i]) + ' H' + (47 + 286 * t / total)
    }
    chart.append(svg('path', { d, fill: 'none', stroke: 'var(--key)', 'stroke-width': 2 }))
    chart.append(svg('text', { x: 47, y: 102 }, '0'))
    chart.append(svg('text', { x: 190, y: 102, 'text-anchor': 'middle' }, '单轮时间 / s'))
    chart.append(svg('text', { x: 333, y: 102, 'text-anchor': 'end' }, total / 1000))
    preview.replaceChildren(chart)
  }
  function plan() {
    const ms = +interval.value
    const repeats = +cycles.value
    const levels = rows.map((r) => r.potential.valueAsNumber)
    const holds = rows.map((r) => r.duration.valueAsNumber)
    const total = holds.reduce((a, b) => a + b, 0)
    const points = total / ms * repeats
    let problem = ''
    rows.forEach(({ potential, duration, n }, i) => {
      const m = levels[i], t = holds[i]
      duration.min = duration.step = String(ms)
      const validMv = Number.isInteger(m) && Math.abs(m) <= limits.maxMv
      const validMs = Number.isInteger(t) && t >= ms && t <= limits.maxMs && t % ms === 0
      n.textContent = validMs ? t / ms : '—'
      potential.setAttribute('aria-invalid', String(!validMv))
      duration.setAttribute('aria-invalid', String(!validMs))
      if (!validMv) problem ||= '第 ' + (i + 1) + ' 段电位请填 −' + limits.maxMv + ' 到 ' + limits.maxMv + ' 的整数。'
      if (!validMs) problem ||= '第 ' + (i + 1) + ' 段时长须为 ' + ms + ' ms 的正整数倍，最多 ' + limits.maxMs + ' ms。'
    })
    if (!limits.intervals.includes(ms) || !Number.isInteger(repeats) || repeats < 1 || repeats > limits.maxCycles)
      problem ||= '请核对采样间隔和循环次数。'
    if (points < 2 || points > limits.maxPoints || total * repeats > limits.maxMs)
      problem ||= '合计 ' + points + ' 点，' + total * repeats / 1000 + ' s。限 2–' + limits.maxPoints + ' 点、' + limits.maxMs / 1000 + ' s 以内。'
    if (problem) preview.replaceChildren(el('span', '修改参数后显示单轮波形'))
    else draw(levels, holds, total)
    return {
      internal: { method: 'STEP', sample_ms: ms, cycles: repeats, levels, durations_ms: holds },
      interval: ms / 1000, points, problem,
    }
  }
  function lock(busy) {
    interval.disabled = cycles.disabled = busy
    add.disabled = busy || rows.length >= limits.maxSteps
    for (const node of body.querySelectorAll('button, input')) node.disabled = busy || !!node.dataset.limit
  }
  append(5, 1000)
  append(-5, 1500)
  append(0, 500)
  render()
  return { panel, interval, cycles, plan, lock }
}
