'use strict'

// A short live table and a detailed view of the same already-saved prefix.
const stagePanel = (() => {
  const fmt = (v, digits = 4) => v == null ? '—' : String(+v.toPrecision(digits))
  const ordinal = (s, row) => s.cycles > 1 ? row.cycle + '·' + row.step : String(row.step)
  const level = (row) => row.sweep ? fmt(row.level) + '→' + fmt(row.to) : fmt(row.level, 5)
  const statusText = (row) => row.invalid ? '溢出' : row.complete ? '已收齐' : row.n + '/' + row.planned + ' 点'
  function change() {
    if (view === 'curve') schedule(0, true)
  }
  function line(s, r, table, full) {
    const tr = table.insertRow()
    tr.classList.toggle('unfinished', !r.complete)
    tr.classList.toggle('invalid', r.invalid)
    const tag = ordinal(s, r)
    const fields = full
      ? [tag, r.sweep ? '扫描' : '阶跃', level(r), r.first + '–' + r.last,
        fmt(r.t0, 7) + '–' + fmt(r.t1, 7), r.n + '/' + r.planned, fmt(r.mean, 7), fmt(r.charge, 7),
        fmt(r.tail, 7), fmt(r.sigma, 5), r.tailCount ?? '—', statusText(r)]
      : [tag, level(r), fmt(r.mean, 3), fmt(r.tail, 3), fmt(r.charge, 3)]
    for (const value of fields) tr.insertCell().textContent = value
    const canZoom = !full && !!r.zoomY
    tr.title = '第 ' + r.cycle + ' 轮 · 第 ' + r.step + ' 段，' + statusText(r) +
      '，第 ' + r.first + '–' + r.last + ' 点。均值 ' + fmt(r.mean, 7) + ' µA，末段 ' +
      fmt(r.tail, 7) + ' µA，电量 ' + fmt(r.charge, 7) + ' µC' + (canZoom ? '。点击放大本段' : '')
    if (canZoom) {
      const zoom = () => {
        if (axes?.stages !== s) return
        plotNav.timeRange(r.t0, r.t1, r.dt, r.zoomY)
      }
      tr.tabIndex = 0
      tr.onclick = zoom
      tr.onkeydown = (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault()
          zoom()
        }
      }
    }
  }
  function table(s, full) {
    const result = el('table', '')
    result.className = 'stageTable'
    const head = result.createTHead().insertRow()
    const key = s.cycles > 1 ? '轮·段' : '段'
    const cols = full
      ? [key, '类型', '设定 / ' + s.unit, '点号', '采样时间 / s', '实收/计划', '均值 / µA', 'ΔQ / µC',
        '末 ' + s.tailPercent + '% / µA', '末段 SD / µA', '末段点数', '状态']
      : [key, s.unit === 'mV' ? 'mV' : 'V', '平均 I', '末段 I', 'ΔQ']
    for (const c of cols) head.append(el('th', c))
    const body = result.createTBody()
    const rows = full ? s.rows : s.rows.slice(-6)
    for (const r of rows) line(s, r, body, full)
    return result
  }
  function block(s, full) {
    const part = el('section', '')
    part.className = 'stageStats'
    const note = (t) => part.append(el('small', t))
    const last = s.rows.at(-1)
    const info = !last.complete ? '第 ' + last.step + ' 段 · ' + statusText(last)
      : s.rows.length > 6 && !full ? '仅列最近 6 段' : s.unit
    if (!full) {
      const row = el('div', '')
      row.append(el('b', '已收齐 ' + s.complete + ' / ' + s.groups + ' 段'), el('span', info))
      part.append(row)
    }
    part.append(table(s, full))
    if (!full) {
      note('电流 / µA　电量 / µC' + (info !== s.unit ? '　' + s.unit : ''))
      if (s.chargeBasis === '由原始电流估算') note('段电量按电流逐点累加，含首个采样间隔。')
      if (s.rows.length > 6) note('点“查看全部”列出每段明细。')
    }
    if (s.estimated) note('平均电流由记录的电量变化除以时长得到。')
    if (s.rows.some((r) => r.invalid)) note('含溢出的段保留原始点，不作定量。')
    if (full) {
      note('电量来源 · ' + s.chargeBasis + '。电流和电量均未按面积归一化。')
      note('每段按实收点计算。完整阶跃取末尾 ' + s.tailPercent +
        '%（向上取整）。SD 为样本标准差，单点或仅有电量时留空。')
      if (s.shift != null) note('按所选参比条件将设定电位加 ' + fmt(s.shift, 7) + ' V 换算至 RHE。')
    }
    return part
  }
  function show(s) {
    $('stageTools').hidden = !s
    if (!s) return
    if (s.shift != null) text('shift', '阶跃设定 · RHE = E参比 ' + signed(s.shift) + ' V')
    else if (s.unit === 'V vs. Ref.') text('shift', '阶跃设定 · 原始参比，待核对换算条件')
    $('notes').append(block(s, false))
  }
  $('stageTail').onchange = change
  return { show, full: (s) => block(s, true) }
})()
