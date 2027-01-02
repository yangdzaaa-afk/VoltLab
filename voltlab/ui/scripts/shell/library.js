'use strict'

// Explicit presentation strings only; isolated controller tests default to Chinese.
const libraryLabel = (zh, en) => typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)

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
const englishTypes = {
  E: 'Potential–current', t: 'Time–current', V: 'Time–potential', U: 'Time–voltage',
  C: 'Time–charge', Z: 'Impedance', ZE: 'Potential–impedance', ZT: 'Time–impedance',
  index: 'Index', Q: 'Frequency shift',
}
const traceTypeLabel = kind => libraryLabel(types[kind], englishTypes[kind] || types[kind])
const checked = () => Array.from(document.querySelectorAll('#files input:checked'), (n) => +n.value)
const primary = (name) =>
  !/ · (正向|反向|同相|正交|分量 [12]|Re|Im|通道 [234]|首块 · 电量|电量)$/.test(name)
let linked = null,
  linkedIds = ''
function associate(plan, ids = checked()) {
  linked = plan ? structuredClone(plan) : null
  linkedIds = linked ? ids.join() : ''
  text('connect', linked ? libraryLabel('条件 · ', "Conditions · ") + linked.name : libraryLabel('套用实验条件', "Apply experiment conditions"))
  desk.decorate($('connect'))
}
function resetAnalysis() {
  hand.leave()
  $('options').reset()
  mode('raw')
  panel(false)
}
// The measurement form and selected analysis curves share controls, not values.
// Only a file's own conditions or an explicit user edit may initialize an
// analysis group. IDs are append-only within a workspace; clear the cache if
// the library is replaced. A later selection never inherits an earlier one.
const conditionScope = (() => {
  const libraryLabel = (zh, en) => typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)
  const groups = new Map()
  let plan = null,
    active = null,
    kind = 'recorded',
    serial = 0,
    recordedArea = false,
    areaAvailable = false,
    refAvailable = false,
    fitScale = null
  const read = () => ({ ref: ref(), area: $('area').value })
  const area = () => (view === 'curve' && recordedArea ? 'recorded' : $('area').value)
  const individual = () =>
    view === 'curve' && (recordedArea || $('options').elements.basis.value === 'recorded')
  const entry = () => ({
    ...read(),
    area: area(),
    basis: $('options').elements.basis.value,
    conditionMode: kind,
    areaAvailable,
    refAvailable,
  })
  const key = (ids) => [...ids].sort((a, b) => a - b).join(',')
  function potentialSignature() {
    const basis = $('options').elements.basis.value
    if (basis !== 'raw') return basis
    const values = ref()
    // Only the reference fields used by the conversion define its scale.
    const number = (v) => v !== '' && v != null && Number.isFinite(Number(v)) ? Number(v) : v
    const keys = values.kind === 'total' ? ['offset']
      : values.kind === 'she' ? ['offset', 'temp', 'ph'] : ['temp', 'ph']
    return JSON.stringify([basis, values.kind, ...keys.map(k => number(values[k]))])
  }
  function retargetFit() {
    const next = potentialSignature()
    if (fitScale !== null && fitScale !== next && files[checked()[0]]?.[1] === 'E') {
      const fields = $('options').elements
      for (const key of ['low', 'high', 'eq', 'target']) {
        if (fields[key]?.value) {
          // Never infer how a user intends to reinterpret an old absolute
          // voltage. These coordinates require explicit input in the new scale.
          fields[key].value = ''
          fields[key].placeholder = libraryLabel('电位标度已改变，请重新填写', "Potential scale changed; enter the values again")
        }
      }
    }
    fitScale = next
  }
  function blank() {
    return { ref: { kind: '', offset: '', temp: '', ph: '' }, area: '' }
  }
  function write(r) {
    const values = r.ref || {}
    for (const k of ['kind', 'offset', 'temp', 'ph']) $(k).value = values[k] ?? ''
    $('area').value = r.area === 'recorded' ? '' : (r.area ?? '')
    reflayout()
  }
  function displayLabels(active = true) {
    const scale = $('options').elements.basis
    const ownRef = active && scale.value === 'recorded'
    const unknown = $('kind').querySelector?.('[value=""]')
    if (unknown) unknown.textContent = ownRef
      ? libraryLabel('按各记录参比', 'Use each record’s reference')
      : libraryLabel('参比未确认', 'Reference not confirmed')
    const option = scale.querySelector?.('[value="recorded"]')
    if (option) option.textContent = libraryLabel('按各记录参比 → RHE', 'Recorded references → RHE')
    const toggle = $('recordedArea')
    if (toggle) {
      toggle.textContent = recordedArea && active ? libraryLabel('各自面积 ✓', 'Individual areas ✓') : libraryLabel('按各自面积', 'Use individual areas')
      toggle.title = libraryLabel('切换每条曲线的已记录面积归一化 / 绝对电流', 'Toggle individual recorded-area normalization / absolute current')
    }
    $('area').placeholder = recordedArea && active ? libraryLabel('各自面积', 'Individual areas') : libraryLabel('选填', 'Optional')
    $('area').title = recordedArea && active
      ? libraryLabel('各曲线使用自己的已记录面积；点击按钮切回绝对电流', 'Each curve uses its recorded area; click to return to absolute current')
      : libraryLabel('电极面积；未填时显示绝对电流', 'Electrode area; absolute current is shown if unspecified')
  }
  function displayModes(active = true) {
    const scale = $('options').elements.basis
    const option = scale.querySelector?.('[value="recorded"]')
    if (option) option.hidden = !active || !refAvailable
    const ownRef = active && scale.value === 'recorded'
    $('kind').disabled = $('offset').disabled = ownRef
    if (ownRef) $('temp').disabled = $('ph').disabled = true
    else reflayout()
    const toggle = $('recordedArea')
    if (toggle) {
      toggle.hidden = !active || !areaAvailable
      toggle.setAttribute('aria-pressed', String(recordedArea && active))
    }
    displayLabels(active)
  }
  function install(r) {
    write(r)
    $('options').elements.basis.value = r.basis ?? 'original'
    recordedArea = r.area === 'recorded'
    areaAvailable = recordedArea || r.areaAvailable === true
    refAvailable = r.basis === 'recorded' || r.refAvailable === true
    kind = r.conditionMode ?? 'recorded'
    displayModes()
    fitScale = potentialSignature()
  }
  function remember() {
    if (active && kind !== 'recorded') groups.set(active, entry())
  }
  function confirm(event) {
    if (view !== 'curve' || !active || (playing && signalInput.active)) return
    ++serial
    if (event?.target === $('area')) recordedArea = false
    kind = 'confirmed'
    retargetFit()
    displayModes()
    remember()
  }
  function switchTo(target) {
    if (view === target) return
    ++serial
    if (target === 'curve') {
      plan = read()
      active = null
    } else {
      active = null
      if (plan) write(plan)
      displayModes(false)
    }
  }
  function select(ids) {
    const selected = key(ids)
    if (active === selected || playing) return
    ++serial
    active = selected
    if (groups.has(selected)) return install(groups.get(selected))
    const type = files[ids[0]]?.[1]
    // Unknown imports start in original volts and absolute amperes. The
    // asynchronous read may fill them only for this precise selection.
    install({ ...blank(), basis: ['E', 'V', 'ZE'].includes(type) ? 'original' : 'raw' })
    if (!ids.length || internalSelection(ids) || we1Selection(ids)) return
    const token = serial
    api('metadata', { ids }).then(
      (data) => {
        if (
          token !== serial ||
          playing ||
          view !== 'curve' ||
          active !== selected ||
          key(checked()) !== selected
        )
          return
        if (!data?.plot?.settings) return
        install(data.plot.settings)
        schedule(0)
      },
      // A failed metadata read leaves the safe defaults in place; preview
      // still obtains the source-bound rules from the Python pipeline.
      () => {},
    )
  }
  function restored(ids, settings) {
    ++serial
    active = null
    const selected = key(ids)
    if (!selected || !settings) return
    if (settings.conditionMode === 'recorded') {
      groups.delete(selected)
      return
    }
    // Old VLT files may have a stale basis with no saved reference; do not
    // read a previous group's reference from the form to fill the gap.
    const shift = settings.shift
    const legacy =
      shift !== '' && shift != null && Number.isFinite(Number(shift))
        ? { ...blank().ref, kind: 'total', offset: String(shift) }
        : null
    const source = settings.ref?.kind ? settings.ref : legacy
    const basis = settings.basis ?? (source ? 'raw' : 'original')
    const saved = {
      ref: { ...blank().ref, ...(source || {}) },
      area: String(settings.area ?? ''),
      basis: basis === 'raw' && !source ? 'original' : basis,
      conditionMode: 'saved',
      areaAvailable: settings.area === 'recorded' || settings.areaAvailable === true,
      refAvailable: basis === 'recorded' || settings.refAvailable === true,
    }
    saved.ref = Object.fromEntries(Object.entries(saved.ref).map(([k, v]) => [k, String(v ?? '')]))
    groups.set(selected, saved)
  }
  function reset() {
    ++serial
    groups.clear()
    active = null
    kind = 'recorded'
    fitScale = null
    recordedArea = areaAvailable = refAvailable = false
    displayModes(false)
  }
  function apply(r, target) {
    if (target === 'wave' && view === 'curve') {
      plan = { ref: { ...blank().ref, ...r.ref }, area: String(r.area ?? '') }
      return
    }
    write(r)
    if (view === 'curve') {
      recordedArea = r.area === 'recorded'
      confirm()
    }
  }
  function attach() {
    const current = $('kind').value
    $('kind').insertBefore(new Option(libraryLabel('参比未确认', "Reference not confirmed"), ''), $('kind').firstChild)
    $('kind').value = current
    const opt = new Option(libraryLabel('按各记录参比 → RHE', "Recorded references → RHE"), 'recorded')
    opt.hidden = true
    $('options').elements.basis.add(opt)
    const toggle = btn(libraryLabel('按各自面积', "Use individual areas"), () => {
      if (!areaAvailable || view !== 'curve' || (playing && signalInput.active)) return
      recordedArea = !recordedArea
      $('area').value = ''
      confirm()
      schedule(0)
    })
    toggle.id = 'recordedArea'
    toggle.title = libraryLabel('切换每条曲线的已记录面积归一化 / 绝对电流', "Toggle individual recorded-area normalization / absolute current")
    toggle.hidden = true
    $('area').parentElement.insertAdjacentElement('afterend', toggle)
    $('strip').addEventListener('input', confirm, true)
    $('options').elements.basis.addEventListener('input', confirm, true)
  }
  return {
    select,
    restored,
    reset,
    apply,
    switch: switchTo,
    attach,
    localize: () => displayLabels(view === "curve"),
    mode: () => kind,
    area,
    individual,
    plan: () => (view === 'wave' || !plan ? read() : structuredClone(plan)),
    save() {
      remember()
      return [...groups]
    },
    restore(entries = []) {
      reset()
      for (const [id, data] of entries) groups.set(id, structuredClone(data))
    },
  }
})()
function applySettings(r, target = 'current') {
  conditionScope.apply(r, target)
}
// Compare at a common scale without silently editing the source records.
// The existing Python condition resolver rejects incompatible known values.
function reviewOverlayConditions(missing) {
  const ids = checked(), scope = ids.join(','), originalRows = ids.map(i => files[i])
  if (view !== 'curve' || playing || ids.length < 2) return
  const current = { basis: $('options').elements.basis.value, ref: ref(), area: conditionScope.area() }
  const pane = el('div', '')
  const basis = select([
    ['raw', libraryLabel('参比电位 → RHE', 'Reference potential → RHE')],
    ['rhe', libraryLabel('原数据已是 RHE，不再换算', 'Source already RHE; no conversion')],
    ['original', libraryLabel('保留原始电位，不换算', 'Keep original potential; no conversion')],
  ])
  basis.value = current.basis === 'recorded' ? 'original' : current.basis
  const kind = select(Array.from($('kind').options).map(o => [o.value, o.textContent]))
  kind.value = current.ref.kind || ''
  function field(value) {
    const input = el('input', '')
    input.value = value ?? ''
    return input
  }
  const offset = field(current.ref.offset), ph = field(current.ref.ph), temp = field(current.ref.temp)
  const area = field(current.area === 'recorded' ? '' : current.area)
  const referenceFields = el('div', '')
  const offsetRow = line(libraryLabel('参比偏移 / V', 'Reference offset / V'), offset)
  const phRow = line('pH', ph), tempRow = line(libraryLabel('温度 / °C', 'Temperature / °C'), temp)
  referenceFields.append(line(libraryLabel('参比电极', 'Reference electrode'), kind), offsetRow, phRow, tempRow)
  const update = () => {
    referenceFields.hidden = basis.value !== 'raw'
    offsetRow.hidden = !['she', 'total'].includes(kind.value)
    phRow.hidden = tempRow.hidden = kind.value === 'total'
  }
  basis.onchange = kind.onchange = update
  update()
  pane.append(el('p', libraryLabel(
    '仅为当前所选曲线补充确认的分析条件，不会改写原始文件。若已记录的参比或面积不同，不能套用同一参数。',
    'Confirm analysis conditions for this selection only. Original files are unchanged. Different known reference offsets or areas cannot be replaced with one common value.',
  )))
  if (missing.reference) pane.append(line(libraryLabel('电位标度', 'Potential scale'), basis), referenceFields)
  if (missing.area) pane.append(line(libraryLabel('电极面积 / cm²（不填则绝对电流）', 'Electrode area / cm² (blank for absolute current)'), area))
  function stillSelected() {
    return pane.isConnected && $('box').open && !playing && view === 'curve' &&
      checked().join(',') === scope && ids.every((i, j) => files[i] === originalRows[j])
  }
  async function apply(original = false) {
    if (!stillSelected() || pane.inert) return
    const options = { ...current }
    if (missing.reference) {
      options.basis = original ? 'original' : basis.value
      options.ref = options.basis === 'raw' ? { kind: kind.value, offset: offset.value.trim(), ph: ph.value.trim(), temp: temp.value.trim() } : {}
    }
    if (missing.area) options.area = original ? '' : area.value.trim()
    pane.inert = true
    try {
      await api('reviewOverlayConditions', { ids, options })
      if (!stillSelected()) return
      associate(null)
      $('options').elements.basis.value = options.basis
      conditionScope.apply(options)
      $('box').close()
      schedule(0)
    } catch (error) {
      if (stillSelected()) text('feedback', error.message)
    } finally {
      if (pane.isConnected) pane.inert = false
    }
  }
  const buttons = el('div', '')
  buttons.append(
    btn(libraryLabel('确认并应用', 'Confirm and apply'), () => apply()),
    btn(libraryLabel('不补充，保留原始单位', 'Do not fill; keep original units'), () => apply(true)),
  )
  pane.append(buttons)
  dialog(libraryLabel('叠图 · 缺少分析条件', 'Overlay · missing analysis conditions'), [pane])
}
function conditions() {
  const options = queue.map((r, i) => [i, code(r.tech) + '　' + r.name])
  if (!options.length)
    return dialog(libraryLabel('套用实验条件', "Apply experiment conditions"), [
      el('p', libraryLabel('先在实验设计里加入实验，或打开一份已保存的方案。', "Add an experiment in Experiment design, or open a saved plan.")),
      btn(libraryLabel('去实验设计', "Go to Experiment design"), () => {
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
      r.area ? r.area + ' cm²' : libraryLabel('面积未填', "Area unspecified"),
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
  dialog(libraryLabel('套用实验条件', "Apply experiment conditions"), [
    line(libraryLabel('选择实验', "Select experiment"), pick),
    summary,
    mismatch,
    el('p', libraryLabel('更新工作区的参比、pH、温度和面积。原始数据和扫速保持不变。限值仅用于离线试算。', "Update workspace reference, pH, temperature and area. Original data and scan rates remain unchanged. Limits are used only for offline estimation.")),
    btn(libraryLabel('应用并更新曲线', "Apply and update curves"), () => {
      associate(queue[+pick.value])
      const scale = $('options').elements.basis
      if (
        ['E', 'V', 'ZE'].includes(activeKind) &&
        ['original', 'recorded'].includes(scale.value) &&
        linked.ref?.kind
      )
        scale.value = 'raw'
      applySettings(linked)
      text('connect', libraryLabel('条件 · ', "Conditions · ") + linked.name)
      $('box').close()
      schedule(0)
    }),
  ])
}
function fourierAvailable(row) {
  return row?.[4] === 'FTACV' && (row[5] === 'FTACV' || row[5] === 'internal') && !!row[6]
}
function internalSelection(ids = checked()) {
  return view === 'curve' && ids.length > 0 && ids.every((i) => files[i]?.[5] === 'internal')
}
function we1Selection(ids = checked()) {
  return view === 'curve' && ids.length > 0 && ids.every((i) => files[i]?.[5] === 'we1')
}
function showResistor(on) {
  $('strip').classList.toggle('resistor', on)
  $('resistorStatus').hidden = !on
  text('resistorPlan', '')
  text('resistorStats', '')
}
let activeKind = null
function updateSelection() {
  if (linked && linkedIds !== checked().join()) associate(null)
  const ids = checked(),
    kind = files[ids[0]]?.[1]
  const resistor = internalSelection(ids),
    passive = resistor || we1Selection(ids)
  showResistor(resistor)
  conditionScope.select(ids)
  if (we1Selection(ids)) $('options').elements.basis.value = 'original'
  text('selected', libraryLabel('已选 ', "Selected ") + ids.length + ' / ' + files.length + libraryLabel(' 条', " traces") + (kind ? '　' + traceTypeLabel(kind) : ''))
  text('plotName', kind ? traceTypeLabel(kind) : libraryLabel('数据曲线', "Data curves"))
  $('batchFiles').disabled = !kind
  $('gridOpen').disabled = !kind
  $('single').disabled = ids.length < 2
  $('same').disabled = !kind
  $('clear').disabled = !files.length
  $('compareConditions').hidden = !files.length
  $('find').hidden = !files.length
  syncRecipe(ids)
  const current = $('mode').value
  activeKind = kind
  $('zAspect').hidden = kind !== 'Z'
  const techniques = ids.map((i) => files[i][4]).filter(Boolean)
  const cycle = kind === 'E' && techniques.every((k) => k === 'CV')
  const allowed = kind === 'Z' ? ['raw', 'bode', 'phase', 'negative', 'eis', 'circuit'] : ['raw']
  if (kind === 'E' && ids.every((i) => fourierAvailable(files[i]))) allowed.push('fourier')
  if ((kind === 'E' && !techniques.includes('SSF')) || kind === 't') allowed.push('autopeak')
  if (
    kind === 't' &&
    techniques.length === ids.length &&
    techniques.every((m) => ['i-t', 'BE', 'CA', 'STEP'].includes(m))
  ) {
    allowed.push('chargeTime')
    if (techniques.every((m) => ['i-t', 'BE'].includes(m))) allowed.push('currentRatio')
  }
  if (ids.length === 1 && files[ids[0]]?.at(-1)?.pulseMode) allowed.push(files[ids[0]].at(-1).pulseMode)
  if (
    ids.length === 1 &&
    ['t', 'C'].includes(kind) &&
    techniques[0] === 'BE' &&
    !files[ids[0]]?.at(-1)?.pre
  )
    allowed.push('netCharge')
  if (
    ids.length === 1 &&
    kind === 't' &&
    techniques[0] === 'SSF' &&
    (resistor || files[ids[0]][5] === 'stages')
  )
    allowed.push('ssfSweep', 'ssfHold')
  if (['E', 't'].includes(kind)) allowed.push('manual')
  if (!passive && kind === 'E' && techniques.every((k) => ['CV', 'LSV', 'TAFEL'].includes(k)))
    allowed.push('tafel', 'corrosion', 'cvmodel')
  if (!passive && kind === 'E' && !techniques.includes('SSF')) allowed.push('special')
  if (!passive && cycle) allowed.push('cap')
  if (!passive && kind === 'E' && quant.get()) allowed.push('report')
  if (kind && kind !== 'Z') allowed.push('transform')
  if (['E', 't', 'V', 'U', 'C', 'Q', 'ZT'].includes(kind)) allowed.push('window')
  mode(allowed.includes(current) ? current : 'raw', allowed)
  const options = $('options').elements
  options.basis.parentElement.hidden = passive || !['E', 'V', 'ZE'].includes(kind)
  options.basis.querySelector('[value="original"]').hidden = !['V', 'E', 'ZE'].includes(kind)
  if (!['V', 'E', 'ZE'].includes(kind) && options.basis.value === 'original') options.basis.value = 'raw'
  const automatic = $('mode').value === 'autopeak'
  $('currentPolarity').hidden =
    passive ||
    kind !== 'E' ||
    !['autopeak', 'special', 'tafel', 'raw', 'window'].includes($('mode').value)
  graphs.sync(automatic && kind === 'E')
  $('timeOptions').hidden = !automatic || kind !== 't'
  $('handTools').hidden = $('mode').value !== 'manual'
  $('peakStyleOption').hidden = !['autopeak', 'manual', 'window'].includes($('mode').value)
  options.r.parentElement.hidden =
    passive ||
    kind !== 'E' ||
    automatic ||
    ['manual', 'special', 'transform', 'corrosion', 'cvmodel', 'fourier'].includes(current)
  const measuring = $('mode').value === 'window'
  $('peakOptions').hidden = !measuring || kind !== 'E'
  $('windowBar').hidden = !measuring
  $('measureNote').hidden = !measuring && !automatic && $('mode').value !== 'manual'
  $('axisUnit').textContent = kind === 'E' ? 'V' : 's'
  $('figure').classList.toggle('measuring', measuring || current === 'corrosion')
  $('relationship').parentElement.hidden =
    ids.length < 3 || !ids.every((i) => files[i][3] && ['CV', 'LSV'].includes(files[i][4]))
  if ($('relationship').parentElement.hidden) $('relationship').value = 'curve'
  const autoCycle = automatic && cycle && techniques.length === ids.length
  options.cycle.parentElement.hidden =
    passive || !cycle || measuring || (options.r.parentElement.hidden && !autoCycle)
  options.r.parentElement.parentElement.hidden =
    options.r.parentElement.hidden && options.cycle.parentElement.hidden
  if (!cycle) options.cycle.value = ''
  const scanInput = ids.length === 1 && ['CV', 'LSV', 'TAFEL'].includes(techniques[0])
  const sweepRate = scanInput && (automatic || $('mode').value === 'raw')
  options.scan.parentElement.hidden =
    passive ||
    kind !== 'E' ||
    (!sweepRate && (!ids.some((i) => files[i][3]) || !['raw', 'transform'].includes($('mode').value)))
  $('options').hidden = !kind
  $('export').hidden = !kind
  $('resultTitle').hidden = !kind
  $('next').hidden = !!kind
  $('same').title = libraryLabel('在搜索结果中选择同方法、同通道的曲线', "Select curves from the same method and channel in search results")
  $('connect').disabled = !kind || passive
  $('connect').hidden = passive
  $('reuseTrial').hidden = ids.length !== 1 || !files[ids[0]]?.at(-1)?.trial
}
// Language changes update only existing labels, not selected IDs, options,
// graph mode, data, linked plans or the partially edited analysis form.
function localizeFileLibrary() {
  if (typeof files === 'undefined' || !$('files') || !$('libraryScope')) return
  const ids = checked(), kind = files[ids[0]]?.[1]
  text('selected', libraryLabel('已选 ', 'Selected ') + ids.length + ' / ' + files.length + libraryLabel(' 条', ' traces') + (kind ? '　' + traceTypeLabel(kind) : ''))
  const plotTitle = $('plotName')?.textContent
  if (view === 'curve' && [types[kind], englishTypes[kind], '数据曲线', 'Data curves'].includes(plotTitle))
    text('plotName', kind ? traceTypeLabel(kind) : libraryLabel('数据曲线', 'Data curves'))
  text('connect', linked ? libraryLabel('条件 · ', 'Conditions · ') + linked.name : libraryLabel('套用实验条件', 'Apply experiment conditions'))
  desk.decorate($('connect'))
  const lines = $('files').children
  if (!files.length && lines[0]?.tagName === 'P') lines[0].textContent = libraryLabel(
    '导入数据后，点文件名单独查看，勾选多条曲线叠加。',
    'After importing, click a filename to view it alone; check multiple curves to overlay them.')
  files.forEach((item, i) => {
    const row = lines[i], name = item[0]
    if (!row) return
    const body = row.querySelector('button'), checkbox = row.querySelector('input')
    if (body) {
      body.title = libraryLabel('单独查看 ', 'View only ') + name
      const labels = body.querySelectorAll('small')
      if (labels[0]) labels[0].textContent = channelLine(item)
      if (labels[1]) labels[1].textContent = libraryFilter.label(item)
    }
    if (checkbox) checkbox.title = libraryLabel('叠加 ', 'Overlay ') + name
  })
  libraryFilter.localize()
  if (view === 'curve') conditionScope.localize()
  if ($('same')) $('same').title = libraryLabel('在搜索结果中选择同方法、同通道的曲线', 'Select curves from the same method and channel in search results')
  const labels = analysisModeLabels()
  for (const button of $('modes').querySelectorAll('[data-mode]')) {
    const label = labels[button.dataset.mode]
    const node = Array.from(button.childNodes).find(n => n.nodeType === 3)
    if (node && label) node.nodeValue = label
  }
  text('toQuant', $('mode').value === 'report'
    ? libraryLabel('编辑定量报告…', 'Edit quantitation report…')
    : libraryLabel('用于标定与定量…', 'Use for calibration and quantitation…'))
}
function selectFiles(ids) {
  if (files[ids[0]]?.[1] !== activeKind) clearIntervalFields()
  const before = checked()
  if (ids.join() !== before.join()) {
    graphs.resetSpeeds()
    $('options').elements.beResidual.value = ''
  }
  for (const c of $('files').querySelectorAll('input')) c.checked = ids.includes(+c.value)
  $('limit').value = 100
  text('pct', '100%')
  switchView('curve')
  libraryFilter.apply()
}
function benchParts(name) {
  const match = name.match(/^(.+?) · 内置电阻 (\d{2}-\d{2}-\d{2})(?: · (.+))?$/)
  if (!match) return null
  return {
    title: [match[1], match[3]].filter(Boolean).join('　'),
    time: match[2].replaceAll('-', ':'),
    label: match[3] || '',
  }
}
function channelLine([name, k, n, rate, technique, origin]) {
  const part = origin === 'internal' && benchParts(name)
  const before = part
    ? libraryLabel('内置电阻　', "Internal resistor　") + part.time
    : ['phases', 'trial'].includes(origin)
      ? technique + libraryLabel(' · 合成试读', " · Synthetic trial")
      : origin === 'we1'
        ? technique + libraryLabel(' · 外接 WE1 模拟电解池', " · External WE1 dummy cell")
        : technique === 'ECN'
          ? 'ECN · ' + (k === 'U' ? libraryLabel('电压', "Voltage") : libraryLabel('电流', "Current"))
          : technique || traceTypeLabel(k)
  return before + '　' + n.toLocaleString() + libraryLabel(' 点', " points") + (rate ? '　' + rate + ' mV/s' : '')
}
function addTraceLine(item, i, selected) {
  const [name, , , , , origin] = item
  const part = origin === 'internal' && benchParts(name)
  const trial = ['phases', 'trial'].includes(origin) && item.at(-1)
  const title = trial?.sample
    ? [trial.phase || trial.channel, trial.sample].filter(Boolean).join('　')
    : part?.title || name
  const k = item[1]
  const line = el('div', ''),
    c = el('input', '')
  const body = btn('', () => selectFiles([i]))
  body.title = libraryLabel('单独查看 ', "View only ") + name
  body.append(el('strong', title), el('small', channelLine(item)))
  const received = libraryFilter.label(item)
  if (received) body.append(el('small', received))
  c.type = 'checkbox'
  c.checked = selected
  c.value = i
  c.title = libraryLabel('叠加 ', "Overlay ") + name
  c.onchange = () => {
    graphs.resetSpeeds()
    $('options').elements.beResidual.value = ''
    selectFiles(
      checked().filter((j) => files[j][1] === k && (files[j][5] ?? null) === (files[i][5] ?? null)),
    )
  }
  line.append(c, body)
  $('files').append(line)
}
function drawFiles(list, ids, errors, restore = false, settings = null) {
  if (list.length < files.length || !list.length) conditionScope.reset()
  if (!restore) {
    graphs.resetSpeeds()
    $('options').elements.beResidual.value = ''
    if (list[ids[0]]?.[1] !== activeKind) clearIntervalFields()
  }
  $('filter').value = ''
  $('limit').value = 100
  text('pct', '100%')
  files = list
  if (typeof refreshPlanName === 'function') refreshPlanName()
  $('files').replaceChildren()
  if (!list.length) $('files').append(el('p', libraryLabel('导入数据后，点文件名单独查看，勾选多条曲线叠加。', "After importing, click a filename to view it alone; check multiple curves to overlay them.")))
  list.forEach((item, i) => addTraceLine(item, i, ids.includes(i)))
  text('errors', errors.join('\n'))
  libraryFilter.refresh(ids)
  if (restore) conditionScope.restored(ids, settings)
  switchView('curve')
  $('library').querySelector('.scroll').scrollTop = 0
  if (ids.length && !errors.length) $('files').children[ids[0]].scrollIntoView({ block: 'nearest' })
}
function setupLibrary() {
  conditionScope.attach()
  bind('gridOpen', openGrid)
  bind('compareConditions', showConditions)
  bind('panelsOpen', () => {
    if (conditionScope.individual())
      throw Error(libraryLabel('按各记录换算当前支持叠图及导出；分图请分别选择曲线的实际条件或使用原始单位。', "Individual recorded conversions currently support overlay and export. For separate panels, select the actual conditions for each curve separately or use the original units."))
    panelView.open()
  })
  bind('connect', conditions)
  bind('reuseTrial', async () => {
    const ids = checked()
    if (playing || ids.length !== 1) return
    const [data] = await api('metadata', ids)
    const plan = data['试读方案']
    if (!plan || code(plan.tech) !== files[ids[0]]?.[4]) throw Error(libraryLabel('试读方案与所选方法不符', "Trial plan does not match the selected method"))
    await api('queue', [plan])
    if (playing || checked().join() !== ids.join()) return
    openDesign(plan)
    status(libraryLabel('已载入试读时的参数与参比条件，原记录和实验序列保持不变', "Loaded trial parameters and reference conditions; original record and experiment sequence remain unchanged"))
  })
  bind('bring', () => $('open').click())
  bind('single', () => selectFiles(checked().slice(0, 1)))
  bind('same', () => {
    const first = files[checked()[0]]
    const channel = (item) => {
      if (item[5] === 'internal') return benchParts(item[0])?.label ?? item[0]
      if (item[5] === 'trial') return item.at(-1).channel
      if (item[5] === 'phases') return item.at(-1).phase
      return item[0].split(' · ').slice(1).join()
    }
    const ids = files.flatMap((item, i) => {
      const match =
        (item[5] ?? null) === (first[5] ?? null) &&
        item[1] === first[1] &&
        item[4] === first[4] &&
        channel(item) === channel(first)
      return match && !$('files').children[i].hidden ? [i] : []
    })
    if (!ids.length) throw Error(libraryLabel('筛选结果中没有同类曲线', "No matching curves in the filtered results"))
    selectFiles(ids)
  })
  $('filter').oninput = libraryFilter.apply
  $('libraryScope').onchange = libraryFilter.apply
}
function analysisModeLabels() {
  return {
    raw: activeKind === 'Z' ? 'Nyquist' : libraryLabel('曲线 / 极值', 'Curve / extrema'),
    ssfSweep: libraryLabel('扫描分段', 'Sweep segments'),
    ssfHold: libraryLabel('阶跃分段', 'Step segments'),
    chargeTime: libraryLabel('累积电量', 'Accumulated charge'),
    netCharge: libraryLabel('扣背景电量', 'Background-subtracted charge'),
    pulseCharge: libraryLabel('积分窗核对', 'Integration-window check'),
    pulsePairs: libraryLabel('两组差值', 'Paired difference'),
    currentRatio: libraryLabel('电流比', 'Current ratio'),
    fourier: libraryLabel('谐波与频谱', 'Harmonics and spectrum'),
    autopeak: libraryLabel('自动寻峰', 'Automatic peak detection'),
    manual: libraryLabel('手动画线', 'Manual baseline'),
    window: files[checked()[0]]?.[1] === 'E' ? libraryLabel('两点基线', 'Two-point baseline') : libraryLabel('区间统计', 'Interval statistics'),
    report: libraryLabel('定量报告', 'Quantitation report'),
    special: libraryLabel('特征图', 'Characteristic plot'),
    tafel: libraryLabel('Tafel 斜率', 'Tafel slope'),
    corrosion: libraryLabel('腐蚀分析', 'Corrosion analysis'),
    cvmodel: libraryLabel('机理拟合', 'Mechanism fitting'),
    cap: 'Cdl / ECSA',
    eis: libraryLabel('快速 RC 拟合', 'Quick RC fit'),
    circuit: libraryLabel('等效电路', 'Equivalent circuit'),
    bode: libraryLabel('Bode 幅值', 'Bode magnitude'),
    negative: libraryLabel('Bode 负相位', 'Bode negative phase'),
    phase: libraryLabel('Bode 相位', 'Bode phase'),
    transform: libraryLabel('数据变换', 'Data transform'),
  }
}
function mode(v, allowed = null) {
  $('mode').value = v
  $('cvModelTools').hidden = v !== 'cvmodel'
  $('ratioReview').hidden = v !== 'currentRatio'
  $('beReview').hidden = v !== 'netCharge'
  $('ftTools').hidden = v !== 'fourier'
  if (v === 'fourier') syncFourier()
  circuits.show(v === 'circuit')
  $('toQuant').hidden =
    !['autopeak', 'window', 'manual', 'report'].includes(v) || !['E', 't'].includes(activeKind)
  text('toQuant', v === 'report' ? libraryLabel('编辑定量报告…', "Edit quantitation report…") : libraryLabel('用于标定与定量…', "Use for calibration and quantitation…"))
  configureTransform()
  for (const k of ['tafel', 'corrosion', 'cap'])
    document.querySelectorAll('.' + k).forEach((n) => (n.hidden = k !== v))
  $('modes').replaceChildren()
  for (const [k, t] of Object.entries(analysisModeLabels())) {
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

function syncFourier() {
  const picked = checked().map((i) => files[i])
  if (!picked.length || !picked.every(fourierAvailable)) return
  const bands = Math.min(...picked.map((r) => r[6].bands))
  const menu = $('ftView')
  const full = picked.every((r) => r[2] === r[6].total)
  const original = picked.every((r) => r[6].old)
  for (const opt of menu.options) {
    const order = /^(?:h|old)(\d)$/.exec(opt.value)
    const valid =
      opt.value === 'reopened'
        ? original
        : (!opt.value.startsWith('old') || full) && (!order || +order[1] <= bands)
    opt.hidden = opt.disabled = !valid
  }
  menu.querySelector('optgroup').hidden = !full && !original
  if (!menu.value || menu.selectedOptions[0]?.disabled) menu.value = 'h1'
  const active = menu.value
  const estimator = $('ftMethod')
  const harmonic = /^(all|h[1-6])$/.test(active)
  const enough = picked.every((r) => r[6].points >= 16)
  $('ftMethodLine').hidden = !harmonic
  estimator.disabled = !harmonic || !enough
  if (!enough) estimator.value = 'fft'
  const fitting = harmonic && estimator.value === 'joint'
  const picker = $('ftPicker')
  picker.replaceChildren()
  const legacy = active.startsWith('old')
  const alignment = $('ftAlignment')
  const canAlign = full && picked.every((r) => r[6].turn) && !legacy && active !== 'reopened'
  $('ftAlignmentLine').hidden = alignment.disabled = !canAlign
  if (!canAlign) alignment.value = 'record'
  const hz = picked[0][6].hz
  const sameHz = picked.every((r) => r[6].hz === hz)
  for (let k = 1; k <= bands; k++) {
    const key = (legacy ? 'old' : 'h') + k
    const b = btn(k + 'f', () => {
      menu.value = key
      menu.dispatchEvent(new Event('input', { bubbles: true }))
    })
    b.setAttribute('aria-pressed', String(active === key))
    b.title = libraryLabel('第 ', "Harmonic ") + k + libraryLabel(' 次谐波', "") + (sameHz ? ' · ' + +(hz * k).toPrecision(6) + ' Hz' : '')
    picker.append(b)
  }
  picker.hidden = bands < 2
  const order = /^(?:h|old)(\d)$/.exec(active)
  const frequency = order ? hz * +order[1] : hz
  const cue = fitting
    ? libraryLabel('每周期同时估计直线背景和 1–6 阶谐波', "Estimate linear background and harmonics 1–6 simultaneously per cycle")
    : harmonic && !enough
      ? libraryLabel('联合拟合至少需要 16 点/周期', "Joint fitting requires at least 16 points per cycle")
      : legacy
        ? active === 'oldDC'
          ? libraryLabel('整段周期均值', "Whole-cycle mean")
          : libraryLabel('按原厂分组取平均绝对偏差', "Mean absolute deviation using CHI grouping")
        : active === 'reopened'
          ? libraryLabel('沿用原厂重开坐标，不改变原始电流', "Use the CHI reopened coordinates without changing original current")
          : active === 'spectrum'
            ? libraryLabel('直流至奈奎斯特频率', "DC to Nyquist frequency")
            : active === 'rms'
              ? libraryLabel('每周期扣除直流均值', "Remove the DC mean per cycle")
              : libraryLabel('每周期一个电位点', "One potential point per cycle")
  const hint = canAlign
    ? alignment.value === 'aligned'
      ? libraryLabel('。对齐仅用于完整记录，原始电流保持不变。', ". Alignment applies only to complete records; original current is unchanged.")
      : libraryLabel('。换向有重复读数，可切换对齐方式。', ". Turning points have repeat readings; alignment can be changed.")
    : ''
  text(
    'ftHint',
    (sameHz ? (order ? '' : libraryLabel('基频 ', "Fundamental ")) + +frequency.toPrecision(6) + ' Hz · ' : '') + cue + hint,
  )
  menu.oninput = estimator.oninput = alignment.oninput = syncFourier
}
