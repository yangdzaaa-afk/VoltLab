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
    for (const [label, value] of d.recording)
      details.append(el('dt', label), el('dd', value))
    extra.append(details)
  }
  for (const warning of d.warnings) {
    const p = el('p', warning)
    p.className = 'caution'
    extra.append(p)
  }
  if (d.samples != null)
    extra.append(el('strong', '预计记录 ' + d.samples.toLocaleString('zh-CN') + (d.recording.length ? ' 点' : ' 点 / 通道')))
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
