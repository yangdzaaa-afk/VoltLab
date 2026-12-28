'use strict'
const drafts = new Map()
let planDetails = 'full'
let pendingScale = false
let currentBasis = 'rhe'
let legacyFields = null
function fieldName(k, key) {
  return labelsByMethod[k]?.[key] || defs[key][0]
}
function rememberPlan() {
  if ($('inputs').childElementCount && edit < 0) drafts.set(tech, { ...row(), basis: currentBasis })
}
function setBasis(v) {
  currentBasis = v
  $('basis').value = v
}
async function changeScale() {
  const target = $('basis').value
  if (currentBasis === target || pendingScale) return
  const request = { ...row(), basis: currentBasis }
  const inputs = $('form')
  pendingScale = true
  inputs.inert = true
  try {
    const result = await api('rebase', { row: request, target })
    if (
      tech !== request.tech ||
      currentBasis !== request.basis ||
      JSON.stringify(ref()) !== JSON.stringify(request.ref)
    )
      throw Error('实验条件已更改，请重新选择输入标度')
    for (const [key, value] of Object.entries(result)) {
      const field = $('field_' + key)
      if (field) field.value = value
    }
    setBasis(target)
    schedule(0)
  } catch (e) {
    setBasis(currentBasis)
    issue(e)
  } finally {
    pendingScale = false
    inputs.inert = false
  }
}
function editSequence(key) {
  const node = $('field_' + key)
  const mixed = key === 'sequence'
  const cols = mixed
    ? ['起点 V', '终点 V', '扫速 mV/s', '阶跃 V', '时长 s']
    : [key === 'steps' ? '电位 V' : '电流 mA', '时长 s']
  const limit = mixed ? 6 : 12
  const table = el('table', '')
  table.className = 'stepEditor'
  const head = table.insertRow()
  for (const title of ['序号', ...cols, '']) head.append(el('th', title))
  function numberRows() {
    Array.from(table.rows)
      .slice(1)
      .forEach((r, i) => (r.cells[0].textContent = i + 1))
  }
  const add = (values) => {
    if (table.rows.length > limit) return text('feedback', '最多 ' + limit + ' 行')
    const r = table.insertRow()
    r.insertCell()
    for (let i = 0; i < cols.length; i++) {
      const field = el('input', '')
      field.value = values[i] ?? ''
      field.setAttribute('aria-label', cols[i])
      r.insertCell().append(field)
    }
    r.insertCell().append(
      btn('移除', () => {
        r.remove()
        numberRows()
      }),
    )
    numberRows()
  }
  const rows = () =>
    Array.from(table.rows)
      .slice(1)
      .map((r) => Array.from(r.querySelectorAll('input'), (i) => i.value.trim()))
  for (const s of node.value.replaceAll('，', ',').replaceAll('：', ':').split(',')) add(s.split(':'))
  const controls = el('div', '')
  controls.className = 'foot'
  controls.append(
    btn('增加一行', () => add(rows().at(-1) || [])),
    btn('应用', () => {
      const list = rows()
      if (!list.length || list.flat().some((s) => !s || !Number.isFinite(Number(s))))
        throw Error('请填完每行数值')
      node.value = list.map((v) => v.join(':')).join(',')
      $('box').close()
      schedule(0)
    }),
  )
  dialog(mixed ? '扫描与阶跃 · 逐组编辑' : key === 'steps' ? '电位阶跃' : '电流阶跃', [
    el(
      'p',
      key === 'currents'
        ? '按表格顺序执行，电流单位 mA。'
        : ($('basis').value === 'rhe' ? '电位相对 RHE。' : '电位相对参比电极。') +
            (mixed ? '起止电位相同可跳过扫描，时长为 0 可跳过阶跃。' : ''),
    ),
    table,
    controls,
  ])
}
function planReport(d) {
  const box = $('notes')
  const extra = el('div', '')
  extra.className = 'planInfo'
  if (legacyFields) {
    const old = el('details', '')
    old.append(el('summary', '旧版参数 · 请核对'))
    for (const [key, value] of Object.entries(legacyFields))
      old.append(el('p', (defs[key]?.[0] || key) + '　' + value))
    extra.append(old)
  }
  for (const warning of d.warnings) {
    const p = el('p', warning)
    p.className = 'caution'
    extra.append(p)
  }
  if (d.samples != null)
    extra.append(el('strong', '预计记录 ' + d.samples.toLocaleString('zh-CN') + ' 点 / 通道'))
  if (d.phases.length) {
    const phases = el('details', '')
    phases.open = d.phases.length <= 6
    const summary = el('summary', '时序 · ' + d.phases.length + ' 个阶段')
    phases.append(summary)
    for (const [title, sec, desc, count] of d.phases) {
      const div = el('div', '')
      div.append(
        el('b', title),
        el('span', (sec == null ? '由测量决定' : time(sec)) + (count > 1 ? ' × ' + count : '')),
      )
      if (desc) div.append(el('small', desc))
      phases.append(div)
    }
    extra.append(phases)
  }
  for (const msg of d.notes) extra.append(el('p', msg))
  extra.append(el('small', '600E 系列手册 · PDF 第 ' + d.page + ' 页'))
  box.append(extra)
  $('detail').hidden = ![
    'cv',
    'scv',
    'dpv',
    'npv',
    'dnpv',
    'swv',
    'acv',
    'shacv',
    'ftacv',
    'hmv',
    'ca',
    'cc',
    'dpa',
    'ddpa',
    'tpa',
    'ipad',
    'step',
    'istep',
    'impt',
    'cp',
  ].includes(tech)
  text('detail', planDetails === 'zoom' ? '看全程' : tech === 'hmv' ? '看转速' : '看局部')
}
