'use strict'
const sweepstepLabel = (zh, en) => typeof planLabel === 'function' ? planLabel(zh, en) : zh

// One row per pair. Within a row the sweep precedes the hold. The preview
// follows real segment duration even when adjacent sweep rates differ.
function sweepStepEditor(limits, reset) {
  const panel = el('section', '')
  panel.id = 'benchSsf'
  const menu = (id, items, unit, initial) => {
    const node = select(items.map((n) => [String(n), n + unit]))
    node.id = id
    node.value = String(initial)
    node.onchange = reset
    return node
  }
  const interval = menu('ssfInterval', limits.intervals, ' ms', 50)
  const increment = menu('ssfIncrement', limits.increments, ' mV', 1)
  const preview = el('div', '')
  preview.className = 'programPreview'
  const top = el('div', '')
  top.className = 'programTitle'
  const count = el('strong', '')
  const add = btn(sweepstepLabel('＋ 加一组', '+ Add pair'), () => {
    if (rows.length >= limits.maxPairs) return
    append(rows.length % 2 ? 10 : -10, rows.length % 2 ? -10 : 10, 20, 0, +interval.value * 10)
    render(rows.length - 1)
  })
  add.id = 'ssfAdd'
  top.append(count, add)
  const labels = el('div', '')
  labels.className = 'programRow programLabels'
  const columns = [sweepstepLabel('起点', 'Start'), sweepstepLabel('终点', 'End'), sweepstepLabel('扫速', 'Scan rate'), sweepstepLabel('阶跃电位', 'Step potential'), sweepstepLabel('保持时长', 'Hold duration')]
  for (const [i, label] of [sweepstepLabel('组', 'Pair'), ...columns, sweepstepLabel('点数', 'Points'), ''].entries()) {
    const cell = el('span', label)
    if (i > 0 && i <= 5) cell.append(el('small', i === 5 ? 'ms' : i === 3 ? 'mV/s' : 'mV'))
    labels.append(cell)
  }
  const body = el('div', '')
  body.className = 'programBody'
  const note = el('p', sweepstepLabel('每组先扫描，再阶跃。起点和终点相同可跳过扫描，时长为 0 可跳过阶跃。', 'Each pair sweeps first, then steps. Equal start and end skip the sweep; duration 0 skips the step.'))
  panel.append(top, labels, body, note)
  const rows = []
  function append(start, end, rate, level, ms) {
    function number(v, min, max) {
      const node = el('input', '')
      node.type = 'number'
      node.min = String(min)
      node.max = String(max)
      node.value = String(v)
      node.oninput = reset
      return node
    }
    const potential = (v) => number(v, -limits.maxMv, limits.maxMv)
    rows.push([potential(start), potential(end), menu('', limits.rates, '', rate),
      potential(level), number(ms, 0, limits.maxMs), el('output', '')])
  }
  function render(focus = -1) {
    body.replaceChildren()
    rows.forEach((fields, i) => {
      const row = el('div', '')
      row.className = 'programRow'
      const title = sweepstepLabel('第 ' + (i + 1) + ' 组', 'Pair ' + (i + 1))
      fields.slice(0, 5).forEach((input, j) => {
        input.id = 'ssf' + ['Start', 'End', 'Rate', 'Level', 'Ms'][j] + i
        input.setAttribute('aria-label', title + (j < 3 ? sweepstepLabel('扫描', 'Sweep ') : '') + columns[j] +
          (j === 4 ? sweepstepLabel('，毫秒', ' milliseconds') : j === 2 ? sweepstepLabel('，毫伏每秒', ' millivolts per second') : sweepstepLabel('，毫伏', ' millivolts')))
      })
      const del = btn('×', () => {
        if (rows.length === 1) return
        rows.splice(i, 1)
        render(Math.min(i, rows.length - 1))
      })
      del.title = sweepstepLabel('删除', 'Delete ') + title
      del.setAttribute('aria-label', del.title)
      row.append(el('span', String(i + 1)), ...fields, del)
      body.append(row)
    })
    count.textContent = sweepstepLabel('扫描与阶跃　', 'Sweep and step · ') + rows.length + ' / ' + limits.maxPairs
    if (panel.isConnected) reset()
    if (focus >= 0) {
      const node = rows[focus][0]
      node.focus({ preventScroll: true })
      node.select()
      node.scrollIntoView({ block: 'nearest' })
    }
  }
  function plan() {
    const dt = +interval.value, dx = +increment.value
    let problem = '', points = 0, elapsed = 0, longest = 0
    const levels = [], holds = [], starts = []
    const pairs = rows.map((fields, i) => {
      const values = fields.slice(0, 5).map((n, j) => j === 2 ? +n.value : n.valueAsNumber)
      const [a, b, r, v, t] = values
      const span = Math.abs(a - b)
      fields[4].step = String(dt)
      const mv = (n) => Number.isInteger(n) && Math.abs(n) <= limits.maxMv
      const validSpan = !span || (span >= 11 && span % dx === 0)
      const validTime = Number.isInteger(t) && t <= limits.maxMs && (!t || (t >= 3 * dt && t % dt === 0))
      const ok = [mv(a), mv(b) && validSpan, limits.rates.includes(r), mv(v), validTime]
      ok.forEach((flag, k) => fields[k].setAttribute('aria-invalid', String(!flag)))
      const title = sweepstepLabel('第 ' + (i + 1) + ' 组', 'Pair ' + (i + 1))
      if (![a, b, v].every(mv)) problem ||= title + sweepstepLabel('电位应填 −10 到 10 mV 的整数。', ' potential must be an integer from −10 to 10 mV.')
      if (!validSpan) problem ||= title + sweepstepLabel('扫描跨度至少 11 mV，且为 ' + dx + ' mV 的倍数。', ' sweep span must be at least 11 mV and a multiple of ' + dx + ' mV.')
      if (!validTime) problem ||= title + sweepstepLabel('阶跃至少 ' + (3 * dt) + ' ms，且为 ' + dt + ' ms 的倍数。', ' step must be at least ' + (3 * dt) + ' ms and a multiple of ' + dt + ' ms.')
      if (!ok[2]) problem ||= title + sweepstepLabel('扫速有误。', ' scan rate is invalid.')
      const n = span / dx + t / dt
      fields[5].textContent = !ok.every(Boolean) ? '—' : n || sweepstepLabel('跳过', 'Skipped')
      fields[5].title = ok.every(Boolean) ? sweepstepLabel('扫描 ' + span / dx + ' 点，阶跃 ' + t / dt + ' 点', 'Sweep ' + span / dx + ' points, step ' + t / dt + ' points') : ''
      if (span) {
        starts.push(a)
        levels.push(b)
        holds.push(1000 * span / r)
        longest = Math.max(longest, 1000 * dx / r)
      }
      if (t) {
        starts.push(null)
        levels.push(v)
        holds.push(t)
        longest = Math.max(longest, dt)
      }
      points += n
      elapsed += 1000 * span / r + t
      return values
    })
    if (!limits.intervals.includes(dt) || !limits.increments.includes(dx)) problem ||= sweepstepLabel('请核对采样间隔和扫描增量。', 'Check sampling interval and sweep increment.')
    if (!points) problem ||= sweepstepLabel('至少启用一段扫描或阶跃。', 'Enable at least one sweep or step.')
    if (points > limits.maxPoints || elapsed > limits.maxMs) problem ||= sweepstepLabel('共 ' + points + ' 点，' + elapsed / 1000 + ' s。检查限 ' + limits.maxPoints + ' 点、' + limits.maxMs / 1000 + ' s。', 'Total ' + points + ' points, ' + elapsed / 1000 + ' s. Check limits: ' + limits.maxPoints + ' points, ' + limits.maxMs / 1000 + ' s.')
    if (problem) preview.replaceChildren(el('span', sweepstepLabel('修改参数后显示设定波形', 'Adjust parameters to display the programmed waveform')))
    else drawBenchCycle(preview, limits, levels, holds, elapsed, null, starts)
    return {
      internal: { method: 'SSF', pairs, sample_ms: dt, increment: dx },
      interval: longest / 1000, points, seconds: elapsed / 1000, problem,
    }
  }
  function lock(busy) {
    interval.disabled = increment.disabled = busy
    add.disabled = busy || rows.length >= limits.maxPairs
    for (const field of body.querySelectorAll('input,select')) field.disabled = busy
    for (const button of body.querySelectorAll('button')) button.disabled = busy || rows.length < 2
  }
  append(-10, 10, 20, 5, 500)
  append(10, -10, 50, 0, 1000)
  render()
  return { panel, preview, interval, increment, plan, lock }
}
