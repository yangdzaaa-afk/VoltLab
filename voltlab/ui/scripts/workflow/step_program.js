'use strict'
const stepprogramLabel = (zh, en) => typeof planLabel === 'function' ? planLabel(zh, en) : zh

// A deliberately separate, bounded program for the built-in resistor. No sample
// potentials, pH corrections or offsets are inherited from the experiment form.
function stepProgramEditor(limits, reset) {
  const panel = el('section', '')
  panel.id = 'benchSteps'
  const interval = select(limits.intervals.map((n) => [String(n), n + ' ms']))
  interval.id = 'benchStepInterval'
  interval.value = '50'
  const cycles = select(Array.from({ length: limits.maxCycles }, (_, i) => [String(i + 1), stepprogramLabel((i + 1) + ' 轮', (i + 1) + ' cycles')]))
  cycles.id = 'benchStepCycles'
  cycles.value = '2'
  cycles.onchange = interval.onchange = reset
  const head = el('div', '')
  head.className = 'programTitle'
  const add = btn(stepprogramLabel('＋ 加一段', '+ Add step'), () => {
    if (rows.length >= limits.maxSteps) return
    append(0, +interval.value * 10)
    render(rows.length - 1)
  })
  add.id = 'benchStepAdd'
  const heading = el('strong', stepprogramLabel('阶跃顺序', 'Step order'))
  head.append(heading, add)
  const columns = el('div', '')
  columns.className = 'programRow programLabels'
  for (const label of [stepprogramLabel('段', 'Step'), stepprogramLabel('电位 / mV', 'Potential / mV'), stepprogramLabel('时长 / ms', 'Duration / ms'), stepprogramLabel('点数', 'Points'), '']) columns.append(el('span', label))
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
      const title = stepprogramLabel('第 ' + (i + 1) + ' 段', 'Step ' + (i + 1))
      potential.id = 'benchStepMv' + i
      duration.id = 'benchStepMs' + i
      potential.setAttribute('aria-label', title + stepprogramLabel('电位，毫伏', ' potential, millivolts'))
      duration.setAttribute('aria-label', title + stepprogramLabel('时长，毫秒', ' duration, milliseconds'))
      const action = (label, caption, run, disabled) => {
        const node = btn(label, run)
        node.setAttribute('aria-label', caption + title)
        node.title = caption + title
        node.dataset.limit = disabled ? '1' : ''
        node.disabled = disabled
        return node
      }
      const up = action('↑', stepprogramLabel('上移', 'Move up '), () => {
        if (!i) return
        rows.splice(i - 1, 0, rows.splice(i, 1)[0])
        render(i - 1)
      }, !i)
      const down = action('↓', stepprogramLabel('下移', 'Move down '), () => {
        if (i + 1 === rows.length) return
        rows.splice(i + 1, 0, rows.splice(i, 1)[0])
        render(i + 1)
      }, i === rows.length - 1)
      const remove = action('×', stepprogramLabel('删除', 'Delete '), () => {
        if (rows.length < 2) return
        rows.splice(i, 1)
        render(Math.min(i, rows.length - 1))
      }, rows.length === 1)
      const actions = el('div', '')
      actions.append(up, down, remove)
      row.append(el('span', String(i + 1)), potential, duration, n, actions)
      body.append(row)
    })
    heading.textContent = stepprogramLabel('阶跃顺序　', 'Step order · ') + rows.length + ' / ' + limits.maxSteps
    if (focus >= 0) {
      const node = rows[focus].potential
      node.focus({ preventScroll: true })
      node.select()
      node.scrollIntoView({ block: 'nearest' })
    }
    if (panel.isConnected) reset()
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
      if (!validMv) problem ||= stepprogramLabel('第 ' + (i + 1) + ' 段电位请填 −' + limits.maxMv + ' 到 ' + limits.maxMv + ' 的整数。', 'Step ' + (i + 1) + ' potential must be an integer from −' + limits.maxMv + ' to ' + limits.maxMv + '.')
      if (!validMs) problem ||= stepprogramLabel('第 ' + (i + 1) + ' 段时长须为 ' + ms + ' ms 的正整数倍，最多 ' + limits.maxMs + ' ms。', 'Step ' + (i + 1) + ' duration must be a positive integer multiple of ' + ms + ' ms, up to ' + limits.maxMs + ' ms.')
    })
    if (!limits.intervals.includes(ms) || !Number.isInteger(repeats) || repeats < 1 || repeats > limits.maxCycles)
      problem ||= stepprogramLabel('请核对采样间隔和循环次数。', 'Check the sampling interval and cycle count.')
    if (points < 2 || points > limits.maxPoints || total * repeats > limits.maxMs)
      problem ||= stepprogramLabel('合计 ' + points + ' 点，' + total * repeats / 1000 + ' s。限 2–' + limits.maxPoints + ' 点、' + limits.maxMs / 1000 + ' s 以内。', 'Total ' + points + ' points, ' + total * repeats / 1000 + ' s. Limit 2–' + limits.maxPoints + ' points, at most ' + limits.maxMs / 1000 + ' s.')
    if (problem) preview.replaceChildren(el('span', stepprogramLabel('修改参数后显示单轮波形', 'Adjust parameters to display a single-cycle waveform')))
    else drawBenchCycle(preview, limits, levels, holds, total)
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

// One cycle, with horizontal distances proportional to the actual time.
function drawBenchCycle(preview, limits, levels, holds, total, integration = null, starts = null) {
  const svg = (tag, attrs, title = '') => {
    const s = document.createElementNS('http://www.w3.org/2000/svg', tag)
    for (const [k, v] of Object.entries(attrs)) s.setAttribute(k, v)
    s.textContent = title
    return s
  }
  const chart = svg('svg', { viewBox: '0 0 348 110', role: 'img', 'aria-label': stepprogramLabel('设定电位，横轴时间，纵轴毫伏', 'Set potential, horizontal axis time, vertical axis millivolts') })
  const x = (ms) => 47 + 286 * ms / total
  if (integration) chart.append(svg('rect', { x: x(integration[0]), y: 7, width: 286 * integration[1] / total, height: 82, fill: '#daefea' }))
  const y = (mv) => 48 - mv * 33 / limits.maxMv
  for (const mv of [limits.maxMv, 0, -limits.maxMv]) {
    chart.append(svg('line', { x1: 47, y1: y(mv), x2: 333, y2: y(mv), stroke: mv ? 'var(--line)' : '#afc4c0' }))
    chart.append(svg('text', { x: 40, y: y(mv) + 4, 'text-anchor': 'end' }, mv + (mv ? '' : ' mV')))
  }
  let t = 0, d = 'M47,48'
  for (let i = 0; i < levels.length; i++) {
    t += holds[i]
    if (starts && starts[i] !== null) {
      d += ' V' + y(starts[i]) + ' L' + x(t) + ',' + y(levels[i])
      continue
    }
    d += integration && (i === 1 || i === 2)
      ? ' L' + x(t) + ',' + y(levels[i])
      : ' V' + y(levels[i]) + ' H' + x(t)
  }
  chart.append(svg('path', { d, fill: 'none', stroke: 'var(--key)', 'stroke-width': 2 }))
  chart.append(svg('text', { x: 47, y: 102 }, '0'))
  chart.append(svg('text', { x: 190, y: 102, 'text-anchor': 'middle' }, starts ? stepprogramLabel('程序时间 / s', 'Program time / s') : stepprogramLabel('单轮时间 / s', 'Cycle time / s')))
  chart.append(svg('text', { x: 333, y: 102, 'text-anchor': 'end' }, total / 1000))
  preview.replaceChildren(chart)
}

// Fixed phase order for integrated amperometry. Share the STEP time scale,
// but draw the two sweeps as ramps and show the nominal integration interval.
function integratedProgramEditor(limits, reset) {
  const names = [stepprogramLabel('起始', 'Initial'), stepprogramLabel('正扫', 'Forward sweep'), stepprogramLabel('反扫', 'Reverse sweep'), stepprogramLabel('保持', 'Hold'), stepprogramLabel('氧化', 'Oxidation'), stepprogramLabel('还原', 'Reduction')]
  const windows = [stepprogramLabel('末 10 ms', 'Last 10 ms'), stepprogramLabel('全段', 'Entire phase'), stepprogramLabel('全段', 'Entire phase'), stepprogramLabel('前 10 ms', 'First 10 ms'), '—', '—']
  const panel = el('section', '')
  panel.id = 'benchIpad'
  const preview = el('div', '')
  preview.className = 'programPreview'
  const caption = el('output', '')
  caption.className = 'integrationWindow'
  const cycles = select(Array.from({ length: limits.maxCycles - 4 }, (_, i) => [String(i + 5), stepprogramLabel((i + 5) + ' 轮', (i + 5) + ' cycles')]))
  cycles.id = 'benchIpadCycles'
  cycles.value = '10'
  cycles.onchange = reset
  const labels = el('div', '')
  labels.className = 'programRow programLabels'
  for (const label of [stepprogramLabel('阶段', 'Phase'), stepprogramLabel('电位 / mV', 'Potential / mV'), stepprogramLabel('时长 / ms', 'Duration / ms'), stepprogramLabel('积分段', 'Integration interval')]) labels.append(el('span', label))
  panel.append(labels)
  function input(id, value, min, max, title) {
    const node = el('input', '')
    node.type = 'number'
    node.id = 'benchIpad' + id
    node.value = String(value)
    node.min = String(min)
    node.max = String(max)
    node.step = '1'
    node.title = min + stepprogramLabel(' 至 ', ' to ') + max
    node.setAttribute('aria-label', title)
    node.oninput = reset
    return node
  }
  const fields = names.map((name, i) => {
    const row = el('div', '')
    row.className = 'programRow'
    const mv = input('Mv' + i, [0, 5, -2, 0, 10, -10][i], -limits.maxMv, limits.maxMv, name + stepprogramLabel('电位，毫伏', ' potential, millivolts'))
    const ms = input('Ms' + i, limits.minMs[i], limits.minMs[i], 1000, name + stepprogramLabel('时长，毫秒', ' duration, milliseconds'))
    row.append(el('strong', name), mv, ms, el('span', windows[i]))
    panel.append(row)
    return { mv, ms }
  })
  function plan() {
    const repeats = +cycles.value
    const levels = fields.map(({ mv }) => mv.valueAsNumber)
    const holds = fields.map(({ ms }) => ms.valueAsNumber)
    const total = holds.reduce((a, b) => a + b, 0)
    const scans = holds[1] + holds[2]
    let problem = ''
    fields.forEach(({ mv, ms }, i) => {
      const badMv = !Number.isInteger(levels[i]) || Math.abs(levels[i]) > limits.maxMv
      const badMs = !Number.isInteger(holds[i]) || holds[i] < limits.minMs[i] || holds[i] > 1000
      mv.setAttribute('aria-invalid', String(badMv))
      ms.setAttribute('aria-invalid', String(badMs || ((i === 1 || i === 2) && scans > limits.maxScanMs)))
      if (badMv) problem ||= names[i] + stepprogramLabel('电位请填 −' + limits.maxMv + ' 至 ' + limits.maxMv + ' 的整数。', ' potential must be an integer from −' + limits.maxMv + ' to ' + limits.maxMv + '.')
      if (badMs) problem ||= names[i] + stepprogramLabel('时长请填 ' + limits.minMs[i] + ' 至 1000 ms 的整数。', ' duration must be an integer from ' + limits.minMs[i] + ' to 1000 ms.')
    })
    if (scans > limits.maxScanMs) problem ||= stepprogramLabel('正反扫描合计最多 ' + limits.maxScanMs + ' ms，请缩短其中一段。', 'Forward and reverse sweeps together are limited to ' + limits.maxScanMs + ' ms; shorten one sweep.')
    if (!Number.isInteger(repeats) || repeats < 5 || repeats > limits.maxCycles) problem ||= stepprogramLabel('请核对循环次数。', 'Check the cycle count.')
    if (total * repeats > limits.maxMs) problem ||= stepprogramLabel('检查超过 ' + limits.maxMs / 1000 + ' 秒，请缩短阶段或减少循环次数。', 'Check exceeds ' + limits.maxMs / 1000 + ' s; shorten phases or reduce cycles.')
    if (problem) {
      preview.replaceChildren(el('span', stepprogramLabel('修改参数后显示单轮波形', 'Adjust parameters to display a single-cycle waveform')))
      caption.textContent = ''
    } else {
      drawBenchCycle(preview, limits, levels, holds, total, [holds[0] - 10, scans + 20])
      caption.textContent = stepprogramLabel('积分 ' + (scans + 20) + ' ms　/　单轮 ' + total + ' ms', 'Integration ' + (scans + 20) + ' ms / cycle ' + total + ' ms')
    }
    return {
      internal: { method: 'IPAD', cycles: repeats, levels, durations_ms: holds },
      interval: total / 1000, points: repeats, ...(problem ? { problem } : {}),
    }
  }
  function lock(busy) {
    cycles.disabled = busy
    for (const { mv, ms } of fields) mv.disabled = ms.disabled = busy
  }
  return { panel, preview, cycles, plan, lock, caption }
}
