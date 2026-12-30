'use strict'
const drafts = new Map()
let planDetails = 'full'
let pendingScale = false
let currentBasis = 'rhe'
let currentEntryBasis = 'absolute'
let lastConfirmedPlanConditions = null
let planConditionsReadIssue = ''
function conditionSnapshot(plan) {
  const r = plan.ref || {}
  const ref = Object.fromEntries(
    ['kind', 'offset', 'ph', 'temp'].map((k) => [k, String(r[k] ?? '').trim()]),
  )
  if (!['total', 'she'].includes(ref.kind)) ref.offset = ''
  return { ref, area: String(plan.area ?? '').trim(), basis: plan.basis }
}
function syncConfirmedPlanConditions() {
  const note = $('confirmedPlanStatus')
  if (!note) return
  const current = conditionSnapshot({ ...planConditions(), basis: currentBasis })
  const same =
    lastConfirmedPlanConditions &&
    JSON.stringify(current) === JSON.stringify(conditionSnapshot(lastConfirmedPlanConditions))
  if (lastConfirmedPlanConditions) {
    const when = lastConfirmedPlanConditions.confirmedAt.replace('T', ' ')
    note.textContent = same ? '已记住 · ' + when : '当前条件与上次确认不同，尚未记住；旧值保留。'
    note.title = '上次确认 ' + when + '；再次确认才更新。'
  } else {
    note.textContent =
      planConditionsReadIssue || '尚未记住实验条件。原始参比可直接编排；RHE 需填写有效换算条件。'
    note.title = '只记住明确确认的实验条件，不应用到历史数据。'
  }
}
async function prepareConfirmedPlan() {
  // New workspace starts without assuming an electrode, pH, temperature or
  // area. Saved projects subsequently restore their own draft and numbers.
  if (!$('kind').querySelector('option[value=""]')) $('kind').append(new Option('未指定参比', ''))
  const blank = { ref: { kind: '', offset: '', ph: '', temp: '' }, area: '', basis: 'raw' }
  applySettings(blank, 'wave')
  setBasis('raw')
  lastConfirmedPlanConditions = null
  planConditionsReadIssue = ''
  try {
    const saved = await api('readPlanConditions')
    if (saved) {
      applySettings(saved, 'wave')
      setBasis(saved.basis)
      lastConfirmedPlanConditions = saved
    }
  } catch (e) {
    // Don't replace or attempt to repair a bad settings file automatically.
    planConditionsReadIssue = e.message
  }
  syncConfirmedPlanConditions()
}
async function rememberConfirmedPlan(plan) {
  const saved = await api('confirmPlanConditions', conditionSnapshot(plan))
  lastConfirmedPlanConditions = saved
  planConditionsReadIssue = ''
  syncConfirmedPlanConditions()
  return saved
}
async function rememberCurrentPlanConditions() {
  if (view !== 'wave' || pendingScale || playing) throw Error('请在实验设计页面明确确认静止的实验条件')
  await rememberConfirmedPlan({ ...planConditions(), basis: currentBasis })
  status('已记住本次实验条件；下次新建实验时沿用，不影响历史记录与其他项目')
}
const currentMethod = (k) => ['cp', 'cpcr', 'psa', 'istep'].includes(k)
const currentFields = ['current', 'anodic', 'final', 'rate']
function canUseRhe(r) {
  const required =
    r.kind === 'total' ? ['offset'] : r.kind === 'she' ? ['offset', 'ph', 'temp'] : ['ph', 'temp']
  return !!r.kind && required.every((k) => String(r[k] ?? '').trim())
}
// Defaults originate in physical mA. For a brand-new plan with area,
// initialize density inputs from those defaults, never relabel their numbers.
function currentDefault(key, value, area) {
  const show = (v) => String(Number((Number(v) / area).toPrecision(15)))
  if (currentFields.includes(key)) return show(value)
  if (key === 'currents')
    return value
      .split(',')
      .map((r) => {
        const [ma, sec] = r.split(':')
        return show(ma) + ':' + sec
      })
      .join(',')
  return value
}
function labelCurrentFields() {
  const note = $('currentBasisNote')
  if (note)
    note.textContent =
      currentEntryBasis === 'density'
        ? '设定密度不变；修改面积会重新计算实际电流（mA），请看右侧条件摘要。'
        : '设定为实际电流（mA）；面积不参与换算。'
  for (const key of [...currentFields, 'currents']) {
    const label = document.querySelector('label[for="field_' + key + '"]')
    if (!label) continue
    const base = fieldName(tech, key)
    label.textContent = currentEntryBasis === 'density' ? base.replace('mA', 'mA cm⁻²') : base
  }
}
async function changeCurrentScale() {
  const chooser = $('currentBasis')
  const target = chooser.value
  if (pendingScale || currentEntryBasis === target) {
    chooser.value = currentEntryBasis
    return
  }
  const request = row()
  pendingScale = true
  $('form').inert = true
  try {
    const area = Number(request.area)
    const missing = !Number.isFinite(area) || area <= 0
    let result
    if (missing && target === 'absolute' && currentEntryBasis === 'density') {
      if (
        !confirm(
          '没有有效面积，不能换算电流密度。是否明确把现有数字作为新的绝对电流（mA）设定？该操作不是换算。',
        )
      )
        throw Error('保留电流密度输入，请填写有效面积')
      result = request.fields
    } else {
      result = await api('rebaseCurrent', { row: request, target })
    }
    if (
      tech !== request.tech ||
      currentEntryBasis !== request.currentBasis ||
      planConditions().area !== request.area
    )
      throw Error('实验条件已变更，请重新选择电流单位')
    for (const [key, v] of Object.entries(result)) {
      const field = $('field_' + key)
      if (field) field.value = v
    }
    currentEntryBasis = target
    labelCurrentFields()
    schedule(0)
  } catch (e) {
    chooser.value = currentEntryBasis
    issue(e)
  } finally {
    pendingScale = false
    $('form').inert = false
  }
}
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
  syncConfirmedPlanConditions()
}
async function changeScale() {
  const target = $('basis').value
  if (currentBasis === target || pendingScale) return
  const request = { ...row(), basis: currentBasis }
  const inputs = $('form')
  pendingScale = true
  inputs.inert = true
  try {
    let result
    // A raw input is valid without calibration. Unknown previously prevents
    // even choosing raw from the default RHE state. Require an explicit new
    // interpretation if no mathematical conversion is available.
    if (target === 'raw' && (await api('planReference', { ...request, basis: 'raw' })) == null) {
      if (
        !confirm(
          '参比换算条件未填写完整，无法把 RHE 数值换算为原始参比值。是否明确将现有电位数字作为新的原始参比设定？该操作不是换算。',
        )
      )
        throw Error('保留 RHE 输入，请补齐参比换算条件')
      result = request.fields
    } else {
      result = await api('rebase', { row: request, target })
    }
    if (
      tech !== request.tech ||
      currentBasis !== request.basis ||
      JSON.stringify(planConditions().ref) !== JSON.stringify(request.ref)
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
  if (d.recording.length) {
    const details = el('dl', '')
    details.className = 'planRecording'
    for (const [label, value] of d.recording) details.append(el('dt', label), el('dd', value))
    extra.append(details)
  }
  for (const warning of d.warnings) {
    const p = el('p', warning)
    p.className = 'caution'
    extra.append(p)
  }
  if (d.samples != null)
    extra.append(
      el(
        'strong',
        (d.stopCondition?.timeLimitS != null ? '最多预览记录 ' : '预计记录 ') +
          d.samples.toLocaleString('zh-CN') +
          (d.recording.length ? ' 点' : ' 点 / 通道'),
      ),
    )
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
