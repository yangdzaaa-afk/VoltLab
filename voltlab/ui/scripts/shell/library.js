'use strict'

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
          fields[key].placeholder = '电位标度已改变，请重新填写'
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
  function displayModes(active = true) {
    const scale = $('options').elements.basis
    const option = scale.querySelector?.('[value="recorded"]')
    if (option) option.hidden = !active || !refAvailable
    const ownRef = active && scale.value === 'recorded'
    const unknown = $('kind').querySelector?.('[value=""]')
    if (unknown) unknown.textContent = ownRef ? '按各记录参比' : '参比未确认'
    $('kind').disabled = $('offset').disabled = ownRef
    if (ownRef) $('temp').disabled = $('ph').disabled = true
    else reflayout()
    const toggle = $('recordedArea')
    if (toggle) {
      toggle.hidden = !active || !areaAvailable
      toggle.textContent = recordedArea && active ? '各自面积 ✓' : '按各自面积'
      toggle.setAttribute('aria-pressed', String(recordedArea && active))
    }
    $('area').placeholder = recordedArea && active ? '各自面积' : '选填'
    $('area').title =
      recordedArea && active
        ? '各曲线使用自己的已记录面积；点击按钮切回绝对电流'
        : '电极面积；未填时显示绝对电流'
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
    $('kind').insertBefore(new Option('参比未确认', ''), $('kind').firstChild)
    $('kind').value = current
    const opt = new Option('按各记录参比 → RHE', 'recorded')
    opt.hidden = true
    $('options').elements.basis.add(opt)
    const toggle = btn('按各自面积', () => {
      if (!areaAvailable || view !== 'curve' || (playing && signalInput.active)) return
      recordedArea = !recordedArea
      $('area').value = ''
      confirm()
      schedule(0)
    })
    toggle.id = 'recordedArea'
    toggle.title = '切换每条曲线的已记录面积归一化 / 绝对电流'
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
      const scale = $('options').elements.basis
      if (
        ['E', 'V', 'ZE'].includes(activeKind) &&
        ['original', 'recorded'].includes(scale.value) &&
        linked.ref?.kind
      )
        scale.value = 'raw'
      applySettings(linked)
      text('connect', '条件 · ' + linked.name)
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
  text('selected', '已选 ' + ids.length + ' / ' + files.length + ' 条' + (kind ? '　' + types[kind] : ''))
  text('plotName', kind ? types[kind] : '数据曲线')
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
  options.r.parentElement.parentElement.hidden =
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
  options.cycle.parentElement.hidden =
    !cycle ||
    measuring ||
    automatic ||
    current === 'manual' ||
    current === 'special' ||
    current === 'cvmodel'
  if (!cycle) options.cycle.value = ''
  options.scan.parentElement.hidden =
    passive ||
    kind !== 'E' ||
    !ids.some((i) => files[i][3]) ||
    !['raw', 'transform'].includes($('mode').value)
  if (options.scan.parentElement.hidden) options.scan.value = ''
  $('options').hidden = !kind
  $('export').hidden = !kind
  $('resultTitle').hidden = !kind
  $('next').hidden = !!kind
  $('same').title = '在搜索结果中选择同方法、同通道的曲线'
  $('connect').disabled = !kind || passive
  $('connect').hidden = passive
  $('reuseTrial').hidden = ids.length !== 1 || !files[ids[0]]?.at(-1)?.trial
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
    ? '内置电阻　' + part.time
    : ['phases', 'trial'].includes(origin)
      ? technique + ' · 合成试读'
      : origin === 'we1'
        ? technique + ' · 外接 WE1 模拟电解池'
        : technique === 'ECN'
          ? 'ECN · ' + (k === 'U' ? '电压' : '电流')
          : technique || types[k]
  return before + '　' + n.toLocaleString() + ' 点' + (rate ? '　' + rate + ' mV/s' : '')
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
  body.title = '单独查看 ' + name
  body.append(el('strong', title), el('small', channelLine(item)))
  const received = libraryFilter.label(item)
  if (received) body.append(el('small', received))
  c.type = 'checkbox'
  c.checked = selected
  c.value = i
  c.title = '叠加 ' + name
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
  $('files').replaceChildren()
  if (!list.length) $('files').append(el('p', '导入数据后，点文件名单独查看，勾选多条曲线叠加。'))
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
      throw Error('按各记录换算当前支持叠图及导出；分图请分别选择曲线的实际条件或使用原始单位。')
    panelView.open()
  })
  bind('connect', conditions)
  bind('reuseTrial', async () => {
    const ids = checked()
    if (playing || ids.length !== 1) return
    const [data] = await api('metadata', ids)
    const plan = data['试读方案']
    if (!plan || code(plan.tech) !== files[ids[0]]?.[4]) throw Error('试读方案与所选方法不符')
    await api('queue', [plan])
    if (playing || checked().join() !== ids.join()) return
    openDesign(plan)
    status('已载入试读时的参数与参比条件，原记录和实验序列保持不变')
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
    if (!ids.length) throw Error('筛选结果中没有同类曲线')
    selectFiles(ids)
  })
  $('filter').oninput = libraryFilter.apply
  $('libraryScope').onchange = libraryFilter.apply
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
  text('toQuant', v === 'report' ? '编辑定量报告…' : '用于标定与定量…')
  configureTransform()
  for (const k of ['tafel', 'corrosion', 'cap'])
    document.querySelectorAll('.' + k).forEach((n) => (n.hidden = k !== v))
  $('modes').replaceChildren()
  for (const [k, t] of Object.entries({
    raw: activeKind === 'Z' ? 'Nyquist' : '曲线 / 极值',
    ssfSweep: '扫描分段',
    ssfHold: '阶跃分段',
    chargeTime: '累积电量',
    netCharge: '扣背景电量',
    pulseCharge: '积分窗核对',
    pulsePairs: '两组差值',
    currentRatio: '电流比',
    fourier: '谐波与频谱',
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
    b.title = '第 ' + k + ' 次谐波' + (sameHz ? ' · ' + +(hz * k).toPrecision(6) + ' Hz' : '')
    picker.append(b)
  }
  picker.hidden = bands < 2
  const order = /^(?:h|old)(\d)$/.exec(active)
  const frequency = order ? hz * +order[1] : hz
  const cue = fitting
    ? '每周期同时估计直线背景和 1–6 阶谐波'
    : harmonic && !enough
      ? '联合拟合至少需要 16 点/周期'
      : legacy
        ? active === 'oldDC'
          ? '整段周期均值'
          : '按原厂分组取平均绝对偏差'
        : active === 'reopened'
          ? '沿用原厂重开坐标，不改变原始电流'
          : active === 'spectrum'
            ? '直流至奈奎斯特频率'
            : active === 'rms'
              ? '每周期扣除直流均值'
              : '每周期一个电位点'
  const hint = canAlign
    ? alignment.value === 'aligned'
      ? '。对齐仅用于完整记录，原始电流保持不变。'
      : '。换向有重复读数，可切换对齐方式。'
    : ''
  text(
    'ftHint',
    (sameHz ? (order ? '' : '基频 ') + +frequency.toPrecision(6) + ' Hz · ' : '') + cue + hint,
  )
  menu.oninput = estimator.oninput = alignment.oninput = syncFourier
}
