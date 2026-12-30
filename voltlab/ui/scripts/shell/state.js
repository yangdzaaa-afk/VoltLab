'use strict'

let groups,
  methods,
  defs,
  codes,
  choices,
  labelsByMethod,
  resistorChecks,
  benchLimits,
  tech = 'cv',
  queue = [],
  edit = -1,
  files = [],
  view = 'wave',
  revision = 0,
  timer,
  watching = false
const code = (k) => codes[k] || k.toUpperCase()
const ref = () => Object.fromEntries(['kind', 'offset', 'ph', 'temp'].map((k) => [k, $(k).value]))
// Analysis conditions must not silently replace a saved experimental draft.
const planConditions = () => {
  const p =
    typeof conditionScope === 'undefined' ? { ref: ref(), area: $('area').value } : conditionScope.plan()
  return { ref: { ...p.ref }, area: p.area }
}
const fields = () => Object.fromEntries(new FormData($('form')))
const row = () => ({
  version: 2,
  ...(macroOrigin ? { macro: macroOrigin } : {}),
  ...(legacyFields ? { legacyFields } : {}),
  name: $('name').value.trim(),
  ...planConditions(),
  tech,
  basis: currentBasis,
  ...(currentMethod(tech) ? { currentBasis: currentEntryBasis } : {}),
  fields: fields(),
})
function reflayout() {
  const k = $('kind').value
  $('manual').hidden = !['total', 'she'].includes(k)
  $('temp').disabled = $('ph').disabled = k === 'total'
  $('ph').title = !k ? '可选记录 pH；未指定参比时不换算 RHE' : 'pH'
  $('temp').title = !k ? '可选记录温度；未指定参比时不换算 RHE' : '温度 / °C'
  $('offset').title = k === 'total' ? 'RHE 减原始电位，已含 pH 项' : '参比相对 SHE 的电位，尚未加 pH 项'
}
function method(k, values = {}, entryBasis = null) {
  // Keep an explicit unknown-reference option; blank pH/temperature may
  // also be saved with a selected electrode type.
  if (!$('kind').querySelector('option[value=""]')) $('kind').append(new Option('未指定参比', ''))
  tech = k
  $('benchStart').hidden = false
  const resistor = resistorChecks.includes(code(k))
  text(
    'benchStart',
    k === 'ocp'
      ? '开路输入检查…'
      : k === 'ecn'
        ? 'ECN · 断夹电流检查…'
        : resistor
          ? code(k) + ' · 内置电阻检查…'
          : code(k) + ' · WE1 检查…',
  )
  $('benchStart').title =
    benchLimits[code(k)]?.title || '查看可用的独立检查与接线要求。不会发送左侧实验参数。'
  const [title, keys] = methods[k]
  text('caption', code(k) + '　' + uiLanguage.methodName(k, title))
  const fresh = !Object.keys(values).length
  const area = Number(planConditions().area)
  currentEntryBasis = currentMethod(k)
    ? entryBasis || (fresh && Number.isFinite(area) && area > 0 ? 'density' : 'absolute')
    : 'absolute'
  $('inputs').replaceChildren()
  for (const key of keys) {
    const label = fieldName(k, key),
      initial = defs[key][1]
    const presets =
      k === 'ftacv'
        ? {
            total: [8192, 16384, 32768, 65536],
            points: [4, 8, 16, 32, 64, 128, 256],
            segments: [1, 2],
          }
        : {}
    if (['ftacv', 'hmv'].includes(k)) presets.sens = Array.from({ length: 12 }, (_, i) => '1e-' + (i + 1))
    const value =
      fresh && currentEntryBasis === 'density'
        ? currentDefault(key, initial, area)
        : (values[key] ?? initial)
    const options = presets[key]?.map((n) => [String(n), String(n)]) || choices[key]
    const node = options ? select(options) : el('input', '')
    node.name = key
    if (presets[key] && !options.some(([v]) => v === String(value))) {
      const matching = options.find(([v]) => Number(v) === Number(value))
      node.add(new Option(matching ? String(value) : value + ' · 待核对', value))
    }
    node.value = value
    node.id = 'field_' + key
    const wrap = line(label, node)
    wrap.firstChild.htmlFor = node.id
    if (['charge', 'endE'].includes(key)) node.placeholder = '选填'
    if (key === 'charge') {
      node.placeholder = '留空不设限'
      node.title =
        '累计原始电量绝对值达到所填库仑数即满足截止条件；本版仅核对记录，实际仪器自动停止尚未验收。'
    }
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
  // The confirmation applies only to the experimental draft, not to the
  // condition strip when it is displaying selected analysis data.
  const remember = btn('记住本次实验条件', rememberCurrentPlanConditions)
  remember.id = 'rememberPlanConditions'
  remember.title = '将当前参比、pH、温度、面积和输入标度记为下次新实验的条件'
  const rememberStatus = el('small', '')
  rememberStatus.id = 'confirmedPlanStatus'
  const confirmation = line('常用条件', remember)
  $('inputs').prepend(confirmation, rememberStatus)
  syncConfirmedPlanConditions()
  if (['it', 'be'].includes(k)) {
    const cutoff = $('field_charge')
    const note = el(
      'small',
      k === 'it'
        ? '时长和累计电量截止可同时设置。当前仅离线达限核对，硬件自动截止尚未验收。'
        : '累计电量截止选填；本地仅核对，与预电解及终止电流比独立。',
    )
    note.className = 'cutoffNote'
    cutoff.parentElement.after(note)
  }
  if (currentMethod(k)) {
    const units = select([
      ['absolute', 'mA'],
      ['density', 'mA cm⁻²'],
    ])
    units.id = 'currentBasis'
    units.value = currentEntryBasis
    const unitLine = line('电流输入', units)
    units.onchange = changeCurrentScale
    const note = el('small', '')
    note.id = 'currentBasisNote'
    $('inputs').prepend(unitLine, note)
    labelCurrentFields()
  }
  $('methods').replaceChildren()
  const quick = ['cv', 'lsv', 'it', 'ca', 'eis', 'ocp', 'cp']
  if (!quick.includes(k)) quick[6] = k
  for (const key of quick) {
    const button = btn('', () => pick(key))
    button.append(el('b', code(key)))
    button.dataset.methodKey = key
    button.title = uiLanguage.methodName(key, methods[key][0])
    if (key === k) button.className = 'selected'
    $('methods').append(button)
  }
  const more = btn(uiLanguage.label('更多', 'More'), catalog)
  more.id = 'methodMore'
  $('methods').append(more)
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
  if (draft) applySettings(draft, 'wave')
  method(k, draft?.fields, draft?.currentBasis)
  // Fresh values default to RHE only if all relevant fields are present.
  // Preserve the tag of a saved draft, even if its reference is incomplete.
  setBasis(draft?.basis || (canUseRhe(planConditions().ref) ? 'rhe' : 'raw'))
  text('enqueue', '加入实验序列')
  $('name').value = code(k) + '_' + String(queue.length + 1).padStart(2, '0')
  switchView('wave')
}
