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
  // Mark sub-resolution values in the compact table. The detail sheet and
  // tooltips show the unrounded order of magnitude.
  const nominal = v => String(+v.toFixed(6))
  const compactV = v => Math.abs(v) < 0.000005 && v !== 0 ? '≈0' : String(+v.toFixed(5))
  const scale = (v, unit) => Math.abs(v) >= 1000 ? [v / 1000, 'm' + unit] : [v, 'µ' + unit]
  function phaseFields(s, r, full) {
    const voltage = s.voltage
    const brief = [r.step, voltage ? fmt(r.level) : nominal(r.level), voltage ? compactV(r.mean) : fmt(r.mean / s.iScale),
      voltage ? compactV(r.end) : fmt(r.end / s.iScale)]
    if (!full) return voltage ? brief : [...brief, fmt(r.charge == null ? null : r.charge / s.qScale, 4)]
    return [r.step, fmt(r.level, 7), r.first + '–' + r.last, fmt(r.t0, 7) + '–' + fmt(r.t1, 7),
      fmt(r.totalTime, 7), r.n + '/' + r.planned, fmt(r.mean, 7), fmt(r.end, 7),
      ...(voltage ? [] : [fmt(r.charge, 7)]), statusText(r)]
  }

  function phaseCols(s, full) {
    const unit = s.unit.startsWith('V') ? 'V' : s.unit
    if (!full) return s.voltage ? ['段', unit, '均值 V', '末值 V'] : ['段', unit, '平均 I', '末值 I', 'ΔQ']
    return ['程序段', '设定 / ' + s.unit, '点号', '首末点 / s', '累计 / s', '实收/计划',
      '均值 / ' + s.responseUnit, '末值 / ' + s.responseUnit, ...(s.voltage ? [] : ['积分 / µC']), '状态']
  }

  function line(s, r, table, full, origin) {
    const tr = table.insertRow()
    tr.classList.toggle('unfinished', !r.complete)
    tr.classList.toggle('invalid', !!r.invalid)
    const tag = ordinal(s, r)
    const fields = s.phased ? phaseFields(s, r, full) : full
      ? [tag, r.sweep ? '扫描' : '阶跃', level(r), r.first + '–' + r.last,
        fmt(r.t0, 7) + '–' + fmt(r.t1, 7), r.n + '/' + r.planned, fmt(r.mean, 7), fmt(r.charge, 7),
        fmt(r.tail, 7), fmt(r.sigma, 5), r.tailCount ?? '—', statusText(r)]
      : [tag, level(r), fmt(r.mean, 3), fmt(r.tail, 3), fmt(r.charge, 3)]
    for (const value of fields) tr.insertCell().textContent = value
    const canZoom = !!r.zoomY && (!full || (!playing && axes?.stages === origin))
    tr.title = s.phased ? s.phase + ' · 第 ' + r.step + ' 段 · ' + statusText(r) + ' · 末值 ' + fmt(r.end, 7) + ' ' + s.responseUnit +
      ' · 累计 ' + fmt(r.totalTime, 7) + ' s' + (canZoom ? '。点击放大本段' : '') : '第 ' + r.cycle + ' 轮 · 第 ' + r.step + ' 段，' + statusText(r) +
      '，第 ' + r.first + '–' + r.last + ' 点。均值 ' + fmt(r.mean, 7) + ' µA，末段 ' +
      fmt(r.tail, 7) + ' µA，电量 ' + fmt(r.charge, 7) + ' µC' + (canZoom ? '。点击放大本段' : '')
    if (canZoom) {
      const zoom = () => {
        if (axes?.stages !== origin) return
        if (full) $('box').close()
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
  function table(s, full, origin) {
    const result = el('table', '')
    result.className = 'stageTable'
    const head = result.createTHead().insertRow()
    const key = s.cycles > 1 ? '轮·段' : '段'
    const cols = s.phased ? phaseCols(s, full) : full
      ? [key, '类型', '设定 / ' + s.unit, '点号', '采样时间 / s', '实收/计划', '均值 / µA', 'ΔQ / µC',
        '末 ' + s.tailPercent + '% / µA', '末段 SD / µA', '末段点数', '状态']
      : [key, s.unit === 'mV' ? 'mV' : 'V', '平均 I', '末段 I', 'ΔQ']
    for (const c of cols) head.append(el('th', c))
    const body = result.createTBody()
    const rows = full ? s.rows : s.rows.slice(-6)
    for (const r of rows) line(s, r, body, full, origin)
    return result
  }
  function block(s, full, origin = s) {
    const part = el('section', '')
    part.className = 'stageStats'
    const note = (t) => part.append(el('small', t))
    const last = s.rows.at(-1)
    const info = !last.complete ? '第 ' + last.step + ' 段 · ' + statusText(last)
      : s.received > 6 && !full ? '仅列最近 6 段' : s.unit
    if (s.phased) {
      const iScale = Math.max(...s.rows.slice(-6).flatMap(r => [Math.abs(r.mean), Math.abs(r.end)])) >= 1000 ? 1000 : 1
      const qScale = Math.max(...s.rows.slice(-6).map(r => Math.abs(r.charge || 0))) >= 1000 ? 1000 : 1
      s = { ...s, iScale, qScale }
      const row = el('div', '')
      row.append(el('b', s.phase), el('span', s.complete + ' / ' + s.groups + ' 段完整'))
      part.append(row, table(s, full, origin))
      const current = !full && iScale === 1000 ? 'mA' : 'µA'
      const charge = !full && qScale === 1000 ? 'mC' : 'µC'
      note(s.voltage ? '设定电流 / mA　电位 / ' + s.responseUnit : '设定 / ' + s.unit + '　I / ' + current + '　ΔQ / ' + charge)
      if (s.native != null || s.electrolysis) {
        const showCharge = (v) => {
          const [value, unit] = scale(v, 'C')
          return fmt(value, 5) + ' ' + unit
        }
        const be = s.electrolysis
        if (be) {
          note('累积电量 ' + showCharge(be.q) + (be.net == null ? '' : '　净电量 ' + showCharge(be.net)))
          if (be.net != null) {
            note('预电解末段 ' + be.points + ' 点　背景 ' + fmt(be.residual, 5) + ' µA')
            note('按背景电流扣除 ' + showCharge(be.removed))
          }
        } else note('原厂监测 ' + showCharge(s.native) + ' · 首末点积分 ' + showCharge(last.charge))
      }
      note(s.description)
      if (s.single) note(s.single.label + ' 仅有 1 点，保留在采集条件中。')
      if (!full && s.received > 6) note('仅列最近六段，点“查看全部”查阅其余分段。')
      return part
    }
    if (!full) {
      const row = el('div', '')
      row.append(el('b', '已收齐 ' + s.complete + ' / ' + s.groups + ' 段'), el('span', info))
      part.append(row)
    }
    part.append(table(s, full, origin))
    if (!full) {
      note('电流 / µA　电量 / µC' + (info !== s.unit ? '　' + s.unit : ''))
      if (s.chargeBasis === '由原始电流估算') note('段电量按电流逐点累加，含首个采样间隔。')
      if (s.received > 6) note('点“查看全部”列出每段明细。')
    }
    if (s.estimated) note('平均电流由记录的电量变化除以时长得到。')
    if (s.rows.some((r) => r.invalid)) note('含溢出的段保留原始点，不作定量。')
    if (full) {
      if (s.paged) note('明细按打开时的进度显示，完整记录可在采集结束后导出 Excel。')
      note('电量来源 · ' + s.chargeBasis + '。电流和电量均未按面积归一化。')
      note('每段按实收点计算。完整阶跃取末尾 ' + s.tailPercent +
        '%（向上取整）。SD 为样本标准差，单点或仅有电量时留空。')
      if (s.shift != null) note('按所选参比条件将设定电位加 ' + fmt(s.shift, 7) + ' V 换算至 RHE。')
    }
    return part
  }
  function pages(s, list, copy) {
    const nav = el('div', '')
    nav.className = 'stagePages'
    const status = el('span', '')
    const field = el('input', '')
    field.type = 'number'
    field.min = 1
    field.setAttribute('aria-label', '分段表页码')
    const max = el('span', '')
    const prev = btn('上一页', () => go(pos - 1))
    const next = btn('下一页', () => go(pos + 1))
    const last = btn('到末页', () => go(total - 1))
    nav.append(status, prev, field, max, next, last)
    let token, pending = false, total = 1, pos = 0
    function update() {
      field.value = pos + 1
      field.max = total
      max.textContent = '/ ' + total + ' 页'
      copy.disabled = field.disabled = pending || !token
      prev.disabled = pending || pos === 0
      last.disabled = next.disabled = pending || pos === total - 1
    }
    const close = (key) => api('stageClose', {token: key}).catch(issue)
    const active = () => $('box').open && nav.isConnected
    async function go(page) {
      if (pending) return
      if (!Number.isInteger(page) || page < 0 || page >= total) {
        update()
        throw Error('请输入 1 至 ' + total + ' 之间的页码')
      }
      pending = true
      update()
      try {
        const data = await api('stagePage', { method: s.method, page, ...(token ? { token } : {}) })
        if (!active()) return void close(data.token)
        token = data.token
        const view = data.summary
        total = Math.ceil(view.received / data.size)
        pos = page
        const range = (data.start + 1) + '–' + (data.start + view.rows.length)
        status.textContent = '第 ' + range + ' 段，共 ' + view.received + ' 段'
        list.replaceChildren(block(view, true, s))
        text('feedback', '')
      } finally {
        pending = false
        update()
      }
    }
    field.addEventListener('keydown', e => {
      if (e.key === 'Enter') {
        e.preventDefault()
        guard(() => go(+field.value - 1))
      }
    })
    field.onchange = () => guard(() => go(+field.value - 1))
    $('box').addEventListener('close', () => { if (token) close(token) }, { once: true })
    return { nav, load: () => go(0) }
  }
  function show(s) {
    $('stageTools').hidden = !s || !!s.phased
    if (!s) return
    if (s.phased && s.offset != null) text('shift', (s.voltage ? '电位' : '电位设定') + ' · RHE = E参比 ' + signed(s.offset) + ' V')
    else if (s.shift != null) text('shift', '阶跃设定 · RHE = E参比 ' + signed(s.shift) + ' V')
    else if (s.unit === 'V vs. Ref.') text('shift', '阶跃设定 · 原始参比，待核对换算条件')
    $('notes').append(block(s, false))
  }
  $('stageTail').onchange = change
  return { show, pages, full: (s) => block(s, true) }
})()
