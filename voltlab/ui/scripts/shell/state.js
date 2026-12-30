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
  $('benchStart').hidden = false
  const resistor = resistorChecks.includes(code(k))
  text('benchStart', k === 'ocp' ? '开路输入检查…' : k === 'ecn' ? 'ECN · 断夹电流检查…' : resistor ? code(k) + ' · 内置电阻检查…' : code(k) + ' · WE1 检查…')
  $('benchStart').title = benchLimits[code(k)]?.title || '查看可用的独立检查与接线要求。不会发送左侧实验参数。'
  const [title, keys] = methods[k]
  text('caption', code(k) + '　' + title)
  $('inputs').replaceChildren()
  for (const key of keys) {
    const label = fieldName(k, key),
      initial = defs[key][1]
    const presets = k === 'ftacv' ? {
      total: [8192, 16384, 32768, 65536],
      points: [4, 8, 16, 32, 64, 128, 256],
      segments: [1, 2],
    } : {}
    if (['ftacv', 'hmv'].includes(k)) presets.sens = Array.from({ length: 12 }, (_, i) => '1e-' + (i + 1))
    const value = values[key] ?? initial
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
