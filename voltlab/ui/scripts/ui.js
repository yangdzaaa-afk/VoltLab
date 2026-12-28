'use strict'
const $ = (id) => document.getElementById(id)
const text = (id, s) => ($(id).textContent = s)
function el(tag, t) {
  const n = document.createElement(tag)
  n.textContent = t
  return n
}
function btn(t, fn) {
  const b = el('button', t)
  b.type = 'button'
  b.onclick = () => guard(fn)
  return b
}
function status(s, error = false) {
  text('status', s)
  $('status').classList.toggle('error', error)
}
function issue(e) {
  status(e.message, true)
  if ($('box').open) text('feedback', e.message)
}
async function guard(fn) {
  try {
    await fn()
  } catch (e) {
    issue(e)
  }
}
async function api(cmd, p = null) {
  const r = await window.pywebview.api.call(cmd, p)
  if (!r.ok) throw Error(r.error)
  return r.value
}
function bind(id, fn) {
  $(id).onclick = (e) => {
    e.preventDefault()
    guard(fn)
  }
}
function dialog(title, body) {
  text('title', title)
  text('feedback', '')
  $('body').replaceChildren(...body)
  if (!$('box').open) $('box').showModal()
}
function line(label, node) {
  const div = el('div', '')
  div.className = 'line'
  div.append(el('label', label), node)
  return div
}
function select(pairs) {
  const s = el('select', '')
  for (const [v, l] of pairs) s.add(new Option(l, v))
  return s
}
function signed(v) {
  return (v >= 0 ? '+' : '') + v.toFixed(4)
}
function time(s) {
  return s == null
    ? '—'
    : s >= 60
      ? Math.floor(s / 60) + ' min ' + (s % 60).toFixed(1) + ' s'
      : +s.toFixed(5) + ' s'
}
let groups,
  methods,
  defs,
  codes,
  choices,
  labelsByMethod,
  tech = 'cv',
  queue = [],
  edit = -1,
  files = [],
  view = 'wave',
  revision = 0,
  timer,
  watching = false,
  busy = false
const code = (k) => codes[k] || k.toUpperCase()
const ref = () => Object.fromEntries(['kind', 'offset', 'ph', 'temp'].map((k) => [k, $(k).value]))
const fields = () => Object.fromEntries(new FormData($('form')))
const row = () => ({
  version: 2,
  ...(macroOrigin ? { macro: macroOrigin } : {}),
  ...(legacyFields ? { legacyFields } : {}),
  name: $('name').value.trim(),
  ref: ref(),
  area: $('area').value,
  tech,
  basis: $('basis').value,
  fields: fields(),
})
function reflayout() {
  const k = $('kind').value
  $('manual').hidden = !['total', 'she'].includes(k)
  $('temp').disabled = $('ph').disabled = k === 'total'
  $('offset').title = k === 'total' ? 'RHE 减原始电位，已含 pH 项' : '参比相对 SHE 的电位，尚未加 pH 项'
}
function method(k, values = {}) {
  tech = k
  const [title, keys] = methods[k]
  text('caption', code(k) + '　' + title)
  $('inputs').replaceChildren()
  for (const key of keys) {
    const label = fieldName(k, key),
      initial = defs[key][1]
    const node = choices[key] ? select(choices[key]) : el('input', '')
    node.name = key
    node.value = values[key] ?? initial
    node.id = 'field_' + key
    const wrap = line(label, node)
    wrap.firstChild.htmlFor = node.id
    if (['charge', 'endE'].includes(key)) node.placeholder = '选填'
    if (['steps', 'currents', 'sequence'].includes(key)) {
      const change = btn('编辑分步表', () => editSequence(key))
      change.className = 'editSteps'
      wrap.append(change)
      wrap.classList.add('hasSteps')
      node.className = 'sequenceValue'
      node.title = '可直接编辑，或打开表格'
    }
    $('inputs').append(wrap)
  }
  desk.groupInputs(keys, values)
  $('methods').replaceChildren()
  const quick = ['cv', 'lsv', 'it', 'ca', 'eis', 'ocp', 'cp']
  if (!quick.includes(k)) quick[6] = k
  for (const key of quick) {
    const button = btn('', () => pick(key))
    button.append(el('b', code(key)))
    button.title = methods[key][0]
    if (key === k) button.className = 'selected'
    $('methods').append(button)
  }
  $('methods').append(btn('更多', catalog))
}
function catalog() {
  desk.catalog()
}
function pick(k) {
  if (pendingScale) return
  rememberPlan()
  const draft = drafts.get(k)
  legacyFields = null
  macroOrigin = null
  edit = -1
  planDetails = 'full'
  method(k, draft?.fields)
  setBasis(draft?.basis || 'rhe')
  text('enqueue', '加入实验序列')
  $('name').value = code(k) + '_' + String(queue.length + 1).padStart(2, '0')
  switchView('wave')
}
const styles = {}
function switchView(v) {
  const changed = view !== v
  if (changed) {
    plotNav.tool('')
    styles[view] = paper()
    $('styleForm').reset()
    formSet($('styleForm'), styles[v] || {})
    panel(false)
    document.body.classList.remove('focus')
    text('focus', '展开')
  }
  view = v
  document.body.classList.toggle('planView', v === 'wave')
  for (const id of ['wave', 'curve']) $(id).classList.toggle('selected', v === id)
  text('analysisTab', v === 'wave' ? '实验条件' : '分析')
  $('resultTab').hidden = v !== 'curve'
  desk.decorate($('focus'))
  $('windowBar').hidden = v !== 'curve' || $('mode').value !== 'window'
  if (v === 'curve') {
    $('detail').hidden = true
    updateSelection()
  } else {
    $('next').hidden = false
    $('resultTitle').hidden = false
    $('measureNote').hidden = true
    text('plotName', methods[tech][0] + ' · 设定波形')
  }
  schedule(0)
}
function payload() {
  const ids = checked(),
    k = files[ids[0]]?.[1]
  const o = {
    ...Object.fromEntries(new FormData($('options'))),
    area: $('area').value,
    limit: $('limit').value,
    ref: ref(),
    paper: paper(),
  }
  if (k !== 'E') {
    o.r = ''
    o.cycle = ''
    o.scan = ''
  }
  if (o.mode === 'report') o.quant = quant.get()
  if (o.mode === 'cvmodel') o.cvmodel = cvSim.get()
  if (o.mode === 'circuit') o.circuit = circuits.get()
  if (o.mode !== 'manual') delete o.manualData
  if (['autopeak', 'manual', 'special', 'corrosion', 'cvmodel'].includes(o.mode)) {
    o.cycle = ''
    o.scan = ''
    o.r = ''
  }
  if (o.mode === 'transform') {
    o.cycle = ''
    o.r = ''
  }
  if (o.mode === 'window') {
    o.cycle = ''
    if (k !== 'E') o.relationship = 'curve'
  }
  if (activeSteps().length) o.recipe = activeSteps()
  if (linked) o.conditionsFrom = linked
  return { ids, o }
}
function schedule(ms = 220, retain = false) {
  if (view === 'curve') hand.sync()
  plotNav.before()
  chartNotes.sync()
  if (playing) return configureLive(ms)
  clearTimeout(timer)
  const r = ++revision
  for (const id of ['xlsx', 'png', 'svg', 'pdf', 'snapshot', 'vlt']) $(id).disabled = true
  if (retain) $('plot').classList.add('pending')
  else {
    $('plot').removeAttribute('src')
    $('empty').hidden = false
  }
  renderChecks([])
  text('empty', '正在更新…')
  text('readout', '')
  text('notes', '')
  text('shift', 'RHE …')
  clearMetrics()
  for (const line of $('files').children) line.style.removeProperty('--series')
  text('source', view === 'wave' ? '设定值 · 未采集' : '文件数据')
  $('play').disabled = view === 'wave' || !payload().ids.length
  timer = setTimeout(async () => {
    try {
      const needsRef =
        view === 'wave' ||
        (['E', 'V', 'ZE'].includes(files[checked()[0]]?.[1]) &&
          $('options').elements.basis.value === 'raw')
      const shift = needsRef ? await api('reference', ref()) : null
      if (r !== revision) return
      text('shift', needsRef ? 'RHE = E参比 ' + signed(shift) + ' V' : '当前数据不换算电位')
      if (view === 'wave') {
        const d = await api('wave', { ...row(), paper: paper(), detail: planDetails })
        if (r !== revision) return
        plotNav.shown(d.geometry, [d.unit, d.axis])
        image(d.img)
        text('resultTitle', '电位对照 / V')
        const table = el('table', '')
        table.innerHTML = '<tr><th>设定</th><th>RHE</th><th>参比</th></tr>'
        for (const [key, vs] of Object.entries(d.values)) {
          const tr = table.insertRow()
          for (const s of [
            fieldName(tech, key).split(' /')[0],
            ...vs.map((v) => (Math.abs(v) < 0.00005 ? 0 : v).toFixed(4)),
          ])
            tr.insertCell().textContent = s
        }
        if (Object.keys(d.values).length) $('notes').append(table)
        else text('notes', '当前方法无固定电位设定')
        planReport(d)
        $('readout').append(el('b', code(tech)), el('span', d.note), el('b', time(d.duration)))
        text('hint', '仅显示实验设定，未向仪器发送指令。')
        status('离线编排　·　' + methods[tech][0] + '　·　' + d.axis)
      } else {
        text('resultTitle', $('mode').value === 'window' ? '区间结果' : '分析结果')
        $('measureNote').classList.remove('pending')
        text('hint', '')
        text('currentRule', '')
        const p = payload()
        if (!p.ids.length) {
          $('viewTools').hidden = true
          text(
            'empty',
            files.length
              ? '点击左侧文件名查看曲线，勾选多条可叠加'
              : '导入 BIN、TXT、CSV 或 TMP 查看曲线\n也可以监测目录，保存后自动加载新 BIN',
          )
          status('等待数据')
          return
        }
        const result = await api('preview', p)
        const [, , names, , labels] = result
        if (r !== revision) return
        display(result)
        text(
          'source',
          (+p.o.limit < 100 ? '回看 ' + p.o.limit + '% · ' : '') +
            (axes.fit ? p.ids.length + ' 组数据' : names.length + ' 条曲线'),
        )

        for (const id of ['xlsx', 'png', 'svg', 'pdf', 'snapshot', 'vlt'])
          $(id).disabled = +p.o.limit < 100 || !!axes.warning
        if (axes.warning) {
          status(axes.warning)
          return
        }
        status(labels.join('　/　') + '　　' + names.map((n, i) => i + 1 + ' · ' + n).join('　'))
      }
    } catch (e) {
      if (r === revision) {
        $('plot').removeAttribute('src')
        $('empty').hidden = false
        text('empty', e.message)
        text('measureNote', e.message)
        issue(e)
      }
    }
  }, ms)
}
function image(src) {
  $('plot').classList.remove('pending')
  $('empty').hidden = true
  $('plot').src = 'data:image/svg+xml;base64,' + src
}
function table(rows, info) {
  queue = rows
  edit = -1
  macroOrigin = null
  text('enqueue', '加入实验序列')
  $('queue').innerHTML = '<tr><th>名称</th><th>方法</th><th>条件</th><th>时长</th><th>操作</th></tr>'
  if (!rows.length) {
    const td = $('queue').insertRow().insertCell()
    td.colSpan = 5
    td.textContent = '尚未编排实验。设置左侧参数后，可加入单项或批量设置扫速。'
  }
  rows.forEach((r, i) => {
    const tr = $('queue').insertRow()
    for (const t of [r.name, code(r.tech), info[i].note, time(info[i].duration)])
      tr.insertCell().textContent = t
    const ops = tr.insertCell()
    ops.append(
      btn('编辑', () => {
        if (pendingScale) return
        rememberPlan()
        legacyFields = r.legacyFields || null
        macroOrigin = r.macro || null
        edit = i
        planDetails = 'full'
        method(r.tech, r.fields)
        applySettings(r)
        associate(null)
        reflayout()
        setBasis(r.basis)
        $('name').value = r.name
        text('enqueue', '保存修改')
        switchView('wave')
      }),
      btn('移除', () => replace(rows.filter((_, j) => j !== i))),
    )
    if (i)
      ops.append(
        btn('↑', () => {
          let a = rows.slice()
          a.splice(i, 1)
          a.splice(i - 1, 0, r)
          return replace(a)
        }),
      )
  })
  text('total', rows.length + ' 项')
  $('save').disabled = !rows.length
}
async function replace(rows) {
  const data = rows.length ? await api('queue', rows) : []
  table(rows, data)
  $('name').value = code(tech) + '_' + String(queue.length + 1).padStart(2, '0')
}
async function submit() {
  if (pendingScale) return
  const a = queue.slice()
  a[edit < 0 ? a.length : edit] = row()
  await replace(a)
  status('已保存实验条件和参比设置')
}
function series() {
  const n = el('input', '')
  n.value = '3'
  const rates = el('input', '')
  rates.value = tech === 'tafel' ? '0.5,1,2,5,10' : '10,20,40,60,80,100'
  const scan = 'v' in fields() || 'slow' in fields()
  const use = select([['repeat', '重复当前条件'], ...(scan ? [['rates', '不同扫速']] : [])])
  const input = line('重复次数', n),
    ratesLine = line('扫速 / mV s⁻¹', rates)
  ratesLine.hidden = true
  use.onchange = () => {
    input.hidden = use.value === 'rates'
    ratesLine.hidden = !input.hidden
  }
  dialog('批量加入序列', [
    line('方式', use),
    input,
    ratesLine,
    btn('加入序列', async () => {
      const count = Number(n.value)
      if (use.value === 'repeat' && (!Number.isInteger(count) || count < 1 || count > 500))
        throw Error('重复次数限 1 至 500')
      const a =
        use.value === 'rates' ? rates.value.replaceAll('，', ',').split(',') : Array(count).fill(null)
      const rows = a.map((v, i) => {
        const r = row()
        if (v !== null) r.fields['v' in r.fields ? 'v' : 'slow'] = v.trim()
        r.name += '_' + (i + 1)
        return r
      })
      await replace([...queue, ...rows])
      $('box').close()
    }),
  ])
}
const types = {
  E: '电位–电流',
  t: '时间–电流',
  V: '时间–电位',
  U: '时间–电压',
  C: '时间–电量',
  Z: '阻抗谱',
  ZE: '电位–阻抗',
  ZT: '时间–阻抗',
  index: '序号',
  Q: '频移',
}
const checked = () => Array.from(document.querySelectorAll('#files input:checked'), (n) => +n.value)
const primary = (name) =>
  !/ · (正向|反向|同相|正交|分量 [12]|Re|Im|通道 [234]|首块 · 电量|电量)$/.test(name)
let linked = null,
  linkedIds = ''
function associate(plan, ids = checked()) {
  linked = plan ? structuredClone(plan) : null
  linkedIds = linked ? ids.join() : ''
  text('connect', linked ? '条件 · ' + linked.name : '套用实验条件')
  desk.decorate($('connect'))
}
function applySettings(r) {
  for (const k of ['kind', 'offset', 'temp', 'ph']) $(k).value = r.ref[k] ?? ''
  $('area').value = r.area ?? ''
  reflayout()
}
function conditions() {
  const options = queue.map((r, i) => [i, code(r.tech) + '　' + r.name])
  if (!options.length)
    return dialog('套用实验条件', [
      el('p', '先在实验设计里加入实验，或打开一份已保存的方案。'),
      btn('去实验设计', () => {
        $('box').close()
        switchView('wave')
      }),
    ])
  const pick = select(options),
    summary = el('p', ''),
    mismatch = el('p', '')
  mismatch.className = 'mismatch'
  const filename = files[checked()[0]]?.[0]
    .split(' · ')[0]
    .replace(/\.(bin|txt|csv)$/i, '')
    .toLowerCase()
  const matched = queue.filter((r) => r.name.replace(/\.(bin|txt|csv)$/i, '').toLowerCase() === filename)
  if (matched.length === 1) pick.value = queue.indexOf(matched[0])
  let version = 0
  pick.onchange = async () => {
    const current = ++version
    const r = queue[+pick.value],
      ref = r.ref
    const name = Array.from($('kind').options).find((o) => o.value === ref.kind)?.text
    summary.textContent = [
      name,
      ['she', 'total'].includes(ref.kind) ? ref.offset + ' V' : '',
      ref.kind === 'total' ? '' : 'pH ' + ref.ph + '　' + ref.temp + ' °C',
      r.area ? r.area + ' cm²' : '面积未填',
    ]
      .filter(Boolean)
      .join('　')
    const checks = await api('comparePlan', { ids: checked(), row: r })
    if (version === current)
      mismatch.textContent = checks
        .filter(([n, values]) => values.length)
        .map(([n, values]) => n + '\n' + values.join('\n'))
        .join('\n')
  }
  pick.onchange()
  dialog('套用实验条件', [
    line('选择实验', pick),
    summary,
    mismatch,
    el('p', '更新工作区的参比、pH、温度和面积。原始数据和扫速保持不变。限值仅用于离线试算。'),
    btn('应用并更新曲线', () => {
      associate(queue[+pick.value])
      applySettings(linked)
      text('connect', '条件 · ' + linked.name)
      $('box').close()
      schedule(0)
    }),
  ])
}
let activeKind = null
function updateSelection() {
  if (linked && linkedIds !== checked().join()) associate(null)
  const ids = checked(),
    kind = files[ids[0]]?.[1]
  text('selected', '已选 ' + ids.length + ' / ' + files.length + ' 条' + (kind ? '　' + types[kind] : ''))
  text('plotName', kind ? types[kind] : '数据曲线')
  $('batchFiles').disabled = !kind
  $('gridOpen').disabled = !kind
  $('single').disabled = ids.length < 2
  $('same').disabled = !kind
  $('clear').disabled = !files.length
  $('find').hidden = !files.length
  syncRecipe(ids)
  const current = $('mode').value
  activeKind = kind
  $('zAspect').hidden = kind !== 'Z'
  const techniques = ids.map((i) => files[i][4]).filter(Boolean)
  const cycle = kind === 'E' && techniques.every((k) => k === 'CV')
  const allowed = kind === 'Z' ? ['raw', 'bode', 'phase', 'negative', 'eis', 'circuit'] : ['raw']
  if ((kind === 'E' && !techniques.includes('SSF')) || kind === 't') allowed.push('autopeak')
  if (['E', 't'].includes(kind)) allowed.push('manual')
  if (kind === 'E' && techniques.every((k) => ['CV', 'LSV', 'TAFEL'].includes(k)))
    allowed.push('tafel', 'corrosion', 'cvmodel')
  if (kind === 'E' && !techniques.includes('SSF')) allowed.push('special')
  if (cycle) allowed.push('cap')
  if (kind === 'E' && quant.get()) allowed.push('report')
  if (kind && kind !== 'Z') allowed.push('transform')
  if (['E', 't', 'V', 'U', 'C', 'Q', 'ZT'].includes(kind)) allowed.push('window')
  mode(allowed.includes(current) ? current : 'raw', allowed)
  const options = $('options').elements
  options.basis.parentElement.hidden = !['E', 'V', 'ZE'].includes(kind)
  const automatic = $('mode').value === 'autopeak'
  $('currentPolarity').hidden =
    kind !== 'E' || !['autopeak', 'special', 'tafel', 'raw', 'window'].includes($('mode').value)
  graphs.sync(automatic && kind === 'E')
  $('timeOptions').hidden = !automatic || kind !== 't'
  $('handTools').hidden = $('mode').value !== 'manual'
  options.r.parentElement.parentElement.hidden =
    kind !== 'E' ||
    automatic ||
    ['manual', 'special', 'transform', 'corrosion', 'cvmodel'].includes(current)
  const measuring = $('mode').value === 'window'
  $('peakOptions').hidden = !measuring || kind !== 'E'
  $('windowBar').hidden = !measuring
  $('measureNote').hidden = !measuring && !automatic && $('mode').value !== 'manual'
  $('axisUnit').textContent = kind === 'E' ? 'V' : 's'
  $('figure').classList.toggle('measuring', measuring || current === 'corrosion')
  $('relationship').parentElement.hidden =
    ids.length < 3 || !ids.every((i) => files[i][3] && ['CV', 'LSV'].includes(files[i][4]))
  if ($('relationship').parentElement.hidden) $('relationship').value = 'curve'
  options.cycle.parentElement.hidden =
    !cycle ||
    measuring ||
    automatic ||
    current === 'manual' ||
    current === 'special' ||
    current === 'cvmodel'
  if (!cycle) options.cycle.value = ''
  options.scan.parentElement.hidden =
    kind !== 'E' || !ids.some((i) => files[i][3]) || !['raw', 'transform'].includes($('mode').value)
  if (options.scan.parentElement.hidden) options.scan.value = ''
  $('options').hidden = !kind
  $('export').hidden = !kind
  $('resultTitle').hidden = !kind
  $('next').hidden = !!kind
  $('same').title = '在搜索结果中选择同方法、同通道的曲线'
  $('connect').disabled = !kind
}
function selectFiles(ids) {
  if (files[ids[0]]?.[1] !== activeKind) clearIntervalFields()
  const before = checked()
  if (ids.join() !== before.join()) graphs.resetSpeeds()
  for (const c of $('files').querySelectorAll('input')) c.checked = ids.includes(+c.value)
  $('limit').value = 100
  text('pct', '100%')
  switchView('curve')
}
function drawFiles(list, ids, errors, restore = false) {
  if (!restore) {
    graphs.resetSpeeds()
    if (list[ids[0]]?.[1] !== activeKind) clearIntervalFields()
  }
  $('filter').value = ''
  $('limit').value = 100
  text('pct', '100%')
  files = list
  $('files').replaceChildren()
  if (!list.length) $('files').append(el('p', '导入数据后，点文件名单独查看，勾选多条曲线叠加。'))
  list.forEach(([name, k, n, rate, technique], i) => {
    const line = el('div', ''),
      c = el('input', '')
    const body = btn('', () => selectFiles([i]))
    body.title = '单独查看 ' + name
    body.append(
      el('strong', name),
      el(
        'small',
        (technique || types[k]) + '　' + n.toLocaleString() + ' 点' + (rate ? '　' + rate + ' mV/s' : ''),
      ),
    )
    c.type = 'checkbox'
    c.checked = ids.includes(i)
    c.value = i
    c.title = '叠加 ' + name
    c.onchange = () => {
      graphs.resetSpeeds()
      selectFiles(checked().filter((j) => list[j][1] === k))
    }
    line.append(c, body)
    $('files').append(line)
  })
  text('errors', errors.join('\n'))
  switchView('curve')
  $('library').querySelector('.scroll').scrollTop = 0
  if (ids.length && !errors.length) $('files').children[ids[0]].scrollIntoView({ block: 'nearest' })
}
function setupLibrary() {
  bind('gridOpen', openGrid)
  bind('panelsOpen', panelView.open)
  bind('connect', conditions)
  bind('bring', () => $('open').click())
  bind('single', () => selectFiles(checked().slice(0, 1)))
  bind('same', () => {
    const first = files[checked()[0]]
    const channel = (name) => name.split(' · ').slice(1).join()
    const ids = files.flatMap(([name, k, , , m], i) => {
      const match = k === first[1] && m === first[4] && channel(name) === channel(first[0])
      return match && !$('files').children[i].hidden ? [i] : []
    })
    if (!ids.length) throw Error('筛选结果中没有同类曲线')
    selectFiles(ids)
  })
  $('filter').oninput = () => {
    const q = $('filter').value.toLowerCase().trim()
    for (const line of $('files').children) line.hidden = !line.textContent.toLowerCase().includes(q)
  }
}
async function stop() {
  if (watching) await api('stop')
  watching = false
  text('watch', '监测 BIN 目录')
  desk.decorate($('watch'))
  text('live', '仪器采集未接通')
}
async function tick() {
  if (!watching || busy) return
  busy = true
  try {
    const result = await api('tick')
    if (!result || !watching) return
    const [list, ids, errors] = result
    if (ids.length) {
      const k = list[ids.at(-1)][1]
      drawFiles(
        list,
        [...payload().ids, ...ids].filter((i) => list[i][1] === k && list[i][4] === list[ids.at(-1)][4]),
        errors,
      )
    } else {
      text('errors', errors.join('\n'))
      status(errors.join(' / '), true)
    }
  } finally {
    busy = false
  }
}
function mode(v, allowed = null) {
  $('mode').value = v
  $('cvModelTools').hidden = v !== 'cvmodel'
  circuits.show(v === 'circuit')
  $('toQuant').hidden =
    !['autopeak', 'window', 'manual', 'report'].includes(v) || !['E', 't'].includes(activeKind)
  text('toQuant', v === 'report' ? '编辑定量报告…' : '用于标定与定量…')
  configureTransform()
  for (const k of ['tafel', 'corrosion', 'cap'])
    document.querySelectorAll('.' + k).forEach((n) => (n.hidden = k !== v))
  $('modes').replaceChildren()
  for (const [k, t] of Object.entries({
    raw: '曲线 / 极值',
    autopeak: '自动寻峰',
    manual: '手动画线',
    window: files[checked()[0]]?.[1] === 'E' ? '两点基线' : '区间统计',
    report: '定量报告',
    special: '特征图',
    tafel: 'Tafel 斜率',
    corrosion: '腐蚀分析',
    cvmodel: '机理拟合',
    cap: 'Cdl / ECSA',
    eis: '快速 RC 拟合',
    circuit: '等效电路',
    bode: 'Bode 幅值',
    negative: 'Bode 负相位',
    phase: 'Bode 相位',
    transform: '数据变换',
  })) {
    if (allowed && !allowed.includes(k)) continue
    const b = btn(t, () => {
      if (k === 'special' && v !== k) graphs.choose()
      if (k === 'cvmodel' && !cvSim.get()) return cvSim.open()
      if (k === 'circuit' && !circuits.get()) return circuits.open()
      mode(k)
      switchView('curve')
    })
    b.dataset.mode = k
    desk.decorate(b, k)
    b.classList.toggle('selected', k === v)
    $('modes').append(b)
  }
}
async function ports() {
  dialog('CHI660E · USB 串口', [el('p', '正在读取本机设备列表…')])
  const [report, choices] = await api('ports')
  if (!$('box').open) return
  const nodes = [
    el('p', report),
    el('p', '串口列表仅反映本机。未接通实验采集，不能通过此界面开始或停止实验。'),
  ]
  if (choices.length) {
    const port = select([['', '请选择'], ...choices.map((v) => [v, v])])
    const baud = select([
      ['', '请选择'],
      ['115200', '115200'],
      ['19200', '19200'],
    ])
    nodes.push(
      line('已核实的仪器端口', port),
      line('波特率', baud),
      el(
        'p',
        '测试会主动发送 55 和 AA 两个握手字节。请先确认设备为空闲的 660E，断开电解池，关闭其他串口程序。',
      ),
      btn('测试握手', async () => {
        if (!port.value || !baud.value) throw Error('请选择端口和速率')
        if (!confirm('确认所选端口属于空闲的 CHI660E 并发送握手？')) return
        text('feedback', await api('probe', { port: port.value, baud: +baud.value, confirmed: true }))
      }),
    )
  }
  $('body').replaceChildren(...nodes)
}
async function importFiles(retrieve = false, noise = null, test = null) {
  const [list, errors] = test
    ? await api('receiveTest', test)
    : await api(retrieve ? 'retrieve' : 'open', retrieve ? { noise } : null)
  if (list.length === files.length && !errors.length) return
  if ($('box').open) $('box').close()
  await stop()
  const added = list.slice(files.length)
  const first = added[0]?.[1]
  const ids = added.length
    ? added.flatMap(([name, k, , , m], i) =>
        k === first && m === added[0][4] && primary(name) ? [files.length + i] : [],
      )
    : checked()
  if (added.length && !ids.length) ids.push(files.length)
  if (added.length) {
    associate(null)
    $('options').reset()
    mode('raw')
    panel(false)
    text(
      'live',
      test
        ? '接收自检 · 合成信号'
        : added.some((a) => a[0].includes(' · 恢复片段'))
          ? '已取出完整行 · 未确认实验结束'
          : '文件分析 · 请核对参比和标度',
    )
  }
  drawFiles(list, ids, errors)
}
function recoveryDialog() {
  const noise = select([
    ['', '按方法识别'],
    ['I', 'ECN · 电流'],
    ['V', 'ECN · 电压'],
    ['IV', 'ECN · 双通道'],
  ])
  const choose = btn('选择 .tmp 记录…', () => importFiles(true, noise.value || null))
  choose.className = 'primary'
  dialog('恢复中断的实验', [
    el(
      'p',
      '原厂的运行中保存选项开启时，程序会尝试写入 .tmp。适用于 CHI660E 21.02。下一次运行可能覆盖它。',
    ),
    el('p', '只读恢复完整行，末行残缺会注明。请核对参比、量程和采样点，记录本身不能证明实验已结束。'),
    line('ECN 需指定通道', noise),
    choose,
    el('p', '在 VoltLab 里保存的回放和分析请打开“历史记录”。'),
  ])
}
async function inspectPreferences() {
  const data = await api('preferences')
  if (!data) return
  const [file, c] = data
  const table = el('table', '')
  const sign = c.currentSign === 'anodic' ? '氧化为正' : '还原为正'
  for (const [label, value] of [
    ['正电流', sign],
    ['电位轴正向', c.positiveLeft ? '向左' : '向右'],
    ['电流轴正向', c.positiveUp ? '向上' : '向下'],
    ['运行中保存恢复数据', c.retrieve],
    ['结束后自动保存', c.autoSave],
    ['保存时附带 TXT', c.text],
    ['覆盖前提醒', c.warnOverride],
  ]) {
    const r = table.insertRow()
    r.insertCell().textContent = label
    r.insertCell().textContent = typeof value === 'boolean' ? (value ? '开' : '关') : value
  }
  const nodes = [
    el('b', file),
    table,
    el('p', '这里只读所选配置。它可能和历史数据采集时的设置不同，不会改变原厂文件或仪器。'),
  ]
  if (view === 'curve' && activeKind === 'E') {
    nodes.push(
      btn('当前分析采用' + sign, () => {
        $('options').elements.currentSign.value = c.currentSign
        $('box').close()
        schedule(0)
      }),
    )
  }
  dialog('查看原厂设置', nodes)
}
function receiveTests() {
  dialog('离线接收核对', [
    el('p', '用合成的 i-t 信号模拟分批到达。第 351 点特意超过量程。中断样例在第 751 点只收到一个字节。'),
    btn('完整接收 · 1,000 点', () => importFiles(false, null, 'whole')),
    btn('中途断开 · 750 点', () => importFiles(false, null, 'truncated')),
    btn('SWV · 正向、反向与差值', () => importFiles(false, null, 'swv')),
    btn('IMP · 51 个频率', () => importFiles(false, null, 'imp')),
    el(
      'p',
      'SWV 的 240 个点按 13 字节分块。IMP 用 12 Ω 串联 180 Ω 与 80 µF 的并联电路，可在等效电路中验证。',
    ),
    btn('打开接收记录…', () => importFiles()),
    el('p', 'VLRX 是带条件说明的离线测试文件。这里不会打开串口或发送仪器命令。'),
  ])
}
function tools() {
  dialog('工作台设置', [
    btn('图形与坐标轴', () => {
      $('box').close()
      panel(true)
    }),
    btn('批量转换 BIN…', convertBin),
    btn('恢复中断的实验…', recoveryDialog),
    btn('查看原厂设置…', inspectPreferences),
    btn('离线接收核对…', receiveTests),
    btn('USB 端口检查', ports),
    el('p', '期刊图使用本机预设，图形设置中可以选择单栏或双栏，也可自定坐标范围。'),
    el('p', '回放来自已打开的数据，回放时自动保存在本机。工作站尚未接通实验采集。'),
    el('p', '预置参比按 0–60 °C 表值插算。实测总偏移已含 pH 项，不再重复换算。'),
  ])
}
async function init() {
  ;[groups, methods, defs, codes, choices, labelsByMethod] = await api('catalog')
  $('limit').oninput = () => {
    text('pct', $('limit').value + '%')
    schedule(90)
  }
  bind('ports', ports)
  bind('more', tools)
  bind('wave', () => switchView('wave'))
  bind('curve', () => switchView('curve'))
  setupLibrary()
  bind('series', series)
  bind('importMacro', () => importMacro())
  bind('save', async () => status(await api('savequeue', queue)))
  bind('load', async () => {
    if (queue.length && !confirm('替换当前实验序列？')) return
    const rows = await api('load')
    if (rows) {
      await replace(rows)
      switchView('wave')
      $('queue').querySelector('td button')?.click()
    }
  })
  bind('open', () => importFiles())
  bind('watch', async () => {
    if (watching) return stop()
    const folder = await api('watch')
    if (folder) {
      watching = true
      text('live', '监测已保存的 BIN · ' + folder)
      text('watch', '停止监测')
      switchView('curve')
    }
  })
  bind('clear', async () => {
    await stop()
    await api('clear')
    hand.clear()
    chartNotes.clear()
    associate(null)
    $('styleForm').elements.namedItem('series').value = ''
    $('options').reset()
    mode('raw')
    drawFiles([], [], [])
  })
  for (const k of ['xlsx', 'png', 'svg', 'pdf']) bind(k, async () => status(await api(k, payload())))
  $('strip').oninput = () => {
    associate(null)
    reflayout()
    schedule()
  }
  $('form').oninput = (e) => {
    if (e.target.id !== 'basis') view === 'wave' ? schedule() : switchView('wave')
  }
  $('form').onsubmit = (e) => {
    e.preventDefault()
    guard(submit)
  }
  $('options').onsubmit = (e) => e.preventDefault()
  $('options').oninput = () => (view === 'curve' ? schedule() : switchView('curve'))
  $('basis').onchange = changeScale
  bind('detail', () => {
    planDetails = planDetails === 'full' ? 'zoom' : 'full'
    schedule(0)
  })
  await appearanceUI.attach()
  hand.attach()
  setupEditor()
  setupStudio()
  desk.attach()
  batches.attach()
  circuits.attach()
  quant.attach()
  mode('raw')
  method('cv')
  table([], [])
  switchView('wave')
  setInterval(() => guard(tick), 1800)
}
window.addEventListener('pywebviewready', () => guard(init))
