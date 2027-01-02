'use strict'
// Only explicit, catalog-defined presentation text is localized. Backend
// method keys, option values, units, numeric settings and record labels remain
// untouched. Unknown/new catalog labels stay Chinese until reviewed.
function planLabel(zh, en) {
  return typeof uiLanguage !== 'undefined' && typeof uiLanguage.label === 'function'
    ? uiLanguage.label(zh, en)
    : zh
}
const planCatalogLabels = Object.freeze({
  "初始电位 / V": "Initial potential / V",
  "终止电位 / V": "Final potential / V",
  "低电位 / V": "Lower potential / V",
  "高电位 / V": "Upper potential / V",
  "起始方向": "Initial direction",
  "扫描段数": "Sweep segments",
  "扫速 / mV s⁻¹": "Scan rate / mV s⁻¹",
  "电位间隔 / mV": "Potential increment / mV",
  "静置时间 / s": "Quiet time / s",
  "灵敏度 / A V⁻¹": "Sensitivity / A V⁻¹",
  "时长 / s": "Duration / s",
  "采样周期 / s": "Sampling interval / s",
  "累计电量截止 / C": "Charge cutoff / C",
  "未达截止时保护时长 / s": "Guard duration / s",
  "溶出保护时长 / s": "Stripping guard duration / s",
  "低频积分工频": "Mains frequency for low-frequency integration",
  "高频 / Hz": "High frequency / Hz",
  "低频 / Hz": "Low frequency / Hz",
  "点数 / 十倍频": "Points / decade",
  "振幅 / mV": "Amplitude / mV",
  "频率 / Hz": "Frequency / Hz",
  "周期 / s": "Period / s",
  "脉宽 / s": "Pulse width / s",
  "第三电位 / V": "Third potential / V",
  "电位 V · 秒": "Potential V · s",
  "电流 mA · 秒": "Current mA · s",
  "电流 / mA": "Current / mA",
  "终止电流 / mA": "Final current / mA",
  "指定末段终点 / V": "Specified final segment potential / V",
  "段数": "Segments",
  "折返停留 / s": "Reversal hold / s",
  "采样窗 / s": "Sampling window / s",
  "第一脉宽 / s": "First pulse width / s",
  "第二脉宽 / s": "Second pulse width / s",
  "总采样点数": "Total sample points",
  "每周期点数": "Points per cycle",
  "中心转速 / rpm": "Central rotation rate / rpm",
  "调制频率 / Hz": "Modulation frequency / Hz",
  "调制参数 / rpm": "Modulation parameter / rpm",
  "阶跃次数": "Number of steps",
  "每步时长 / s": "Step duration / s",
  "终止电流比 / %": "Current cutoff ratio / %",
  "预电解电位 / V": "Pre-electrolysis potential / V",
  "预电解 / s": "Pre-electrolysis / s",
  "清洗电位 / V": "Cleaning potential / V",
  "清洗时长 / s": "Cleaning duration / s",
  "第二组清洗 / V": "Second cleaning potential / V",
  "第二组清洗 / s": "Second cleaning duration / s",
  "第一电位 / V": "First potential / V",
  "第二电位 / V": "Second potential / V",
  "第四电位 / V": "Fourth potential / V",
  "第一时长 / s": "First duration / s",
  "第二时长 / s": "Second duration / s",
  "第三时长 / s": "Third duration / s",
  "第四时长 / s": "Fourth duration / s",
  "循环次数": "Cycles",
  "第三步递增 / mV": "Third-step increment / mV",
  "峰值电位 / V": "Peak potential / V",
  "正扫 / s": "Forward scan / s",
  "返回电位 / V": "Return potential / V",
  "反扫 / s": "Reverse scan / s",
  "保持电位 / V": "Hold potential / V",
  "保持 / s": "Hold / s",
  "氧化电位 / V": "Oxidation potential / V",
  "氧化 / s": "Oxidation / s",
  "还原电位 / V": "Reduction potential / V",
  "还原 / s": "Reduction / s",
  "重复次数": "Repeats",
  "扫描与阶跃": "Sweep and step",
  "≥ 1 kHz 平均因子": "≥ 1 kHz averaging factor",
  "1–999 Hz 平均数": "1–999 Hz averages",
  "0.1–1 Hz 周期数": "0.1–1 Hz cycles",
  "0.01–0.1 Hz 周期数": "0.01–0.1 Hz cycles",
  "1–10 mHz 周期数": "1–10 mHz cycles",
  "0.1–1 mHz 周期数": "0.1–1 mHz cycles",
  "更低频周期数": "Lower frequency cycles",
  "低频周期数": "Low frequency cycles",
  "阳极电流 / mA": "Anodic current / mA",
  "阴极时长 / s": "Cathodic duration / s",
  "阳极时长 / s": "Anodic duration / s",
  "低电位保持 / s": "Lower potential hold / s",
  "高电位保持 / s": "Upper potential hold / s",
  "电流扫速 / mA s⁻¹": "Current ramp rate / mA s⁻¹",
  "沉积时间 / s": "Deposition time / s",
  "自动量程": "Auto range",
  "同步辅助信号": "Simultaneous auxiliary signal",
  "以开路电位为扫描中心": "Center sweep on measured open-circuit potential",
  "首步开路": "First step open circuit",
  "第二组清洗开路": "Second cleaning open circuit",
  "工作电极 1": "Working electrode 1",
  "实时电流标度数": "Live current scales",
  "直流偏置": "DC bias",
  "高频测量方式": "High frequency mode",
  "噪声通道": "Noise channels",
  "电位增益": "Potential gain",
  "起始极性": "Initial polarity",
  "切换优先级": "Switching priority",
  "电流量程": "Current range",
  "采样间隔策略": "Sampling interval policy",
  "每步调制周期数": "Modulation cycles per step",
  "电解电位 / V": "Electrolysis potential / V",
  "预览时段 / s": "Preview interval / s",
  "正式电解运行时间 / s": "Main electrolysis run time / s",
  "记录间隔 / s": "Recording interval / s",
  "阴极电流 / mA": "Cathodic current / mA",
  "沉积电位 / V": "Deposition potential / V",
  "溶出电流幅值 / mA": "Stripping current magnitude / mA",
  "溶出预览 / s": "Stripping preview / s",
  "起始电位 / V": "Initial potential / V",
  "起始保持 / s": "Initial hold / s",
  "清洗开路": "Cleaning open circuit",
  "首组清洗开路": "First cleaning open circuit",
  "基底开路": "Base open circuit",
  "最长采集时长 / s": "Maximum acquisition duration / s",
  "直流偏置 / V": "DC bias / V",
  "直流电位 / V": "DC potential / V",
  "直流电流偏置": "DC current bias",
  "正向": "Positive",
  "负向": "Negative",
  "关闭": "Off",
  "开启": "On",
  "接通": "Connected",
  "断开": "Disconnected",
  "按量程": "By range",
  "按量程（仅模拟）": "By range (simulation only)",
  "0.01 Hz 低频段": "0.01 Hz low-frequency band",
  "1 Hz 低频段": "1 Hz low-frequency band",
  "100 Hz 低频段": "100 Hz low-frequency band",
  "低于 1 Hz": "Below 1 Hz",
  "低于 100 Hz": "Below 100 Hz",
  "单频（逐频 FFT）": "Single frequency (FFT per tone)",
  "多频傅里叶（未接入）": "Multisine FT (unavailable)",
  "恒流（仅试读）": "Galvanostatic (simulation only)",
  "恒流": "Galvanostatic",
  "电位和电流": "Potential and current",
  "电位": "Potential",
  "电流": "Current",
  "阴极": "Cathodic",
  "阳极": "Anodic",
  "时间": "Time",
  "共用量程": "Shared range",
  "保持输入间隔": "Keep requested interval",
  "计数超限时按原厂倍增": "Double the interval if the counter overflows",
  "分段切换": "Switch per segment",
})
function planCatalogLabel(zh) {
  return planLabel(zh, Object.hasOwn(planCatalogLabels, zh) ? planCatalogLabels[zh] : zh)
}
function planChoices(pairs, tech, key, saved) {
  if (tech === 'cp' && key === 'aux')
    return [
      ['off', planLabel('关闭', 'Off')],
      ['on', planLabel('外部电压', 'External voltage')],
      ['current', planLabel('控制电流监视', 'Current control')],
    ]
  if (tech === 'eis' && key === 'impedance' && saved === 'ft')
    return [
      ...pairs.map(([value, label]) => [value, planCatalogLabel(label)]),
      ['ft', planLabel('单频（旧方案“傅里叶”）', 'Single frequency (legacy “Fourier”)')],
    ]
  if (tech === 'step' && key === 'electrode' && saved === 'on')
    pairs = pairs.filter(([value]) => value === 'on')
  if (key === 'bias') {
    const ac = ['acv', 'shacv'].includes(tech)
    pairs = pairs.filter(([v]) => v === saved || !ac || (v !== 'range' && v !== 'below001'))
    if (['eis', 'impe', 'impt'].includes(tech)) {
      const bands = { below1: '1 Hz 低频段', below100: '100 Hz 低频段' }
      pairs = pairs.map(([v, label]) => [v, bands[v] || label])
    }
  }
  return pairs?.map(([value, label]) => [value, planCatalogLabel(label)])
}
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
    note.textContent = same ? planLabel('已记住 · ', 'Remembered · ') + when : planLabel('当前条件与上次确认不同，尚未记住；旧值保留。', 'Current conditions differ from the last confirmation; not saved yet. Previous values retained.')
    note.title = planLabel('上次确认 ' + when + '；再次确认才更新。', 'Last confirmed ' + when + '; confirm again to update.')
  } else {
    note.textContent =
      planConditionsReadIssue || planLabel('尚未记住实验条件。原始参比可直接编排；RHE 需填写有效换算条件。', 'No experiment conditions remembered. Raw reference plans can be prepared directly; RHE requires valid conversion conditions.')
    note.title = planLabel('只记住明确确认的实验条件，不应用到历史数据。', 'Only explicitly confirmed experiment conditions are remembered; never applied to historical data.')
  }
}
async function prepareConfirmedPlan() {
  // New workspace starts without assuming an electrode, pH, temperature or
  // area. Saved projects subsequently restore their own draft and numbers.
  if (!$('kind').querySelector('option[value=""]')) $('kind').append(new Option(planLabel('未指定参比', 'Reference unspecified'), ''))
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
  if (view !== 'wave' || pendingScale || playing) throw Error(planLabel('请在实验设计页面明确确认静止的实验条件', 'Confirm conditions explicitly in the experiment design view while idle.'))
  await rememberConfirmedPlan({ ...planConditions(), basis: currentBasis })
  status(planLabel('已记住本次实验条件；下次新建实验时沿用，不影响历史记录与其他项目', 'Experiment conditions remembered for the next new experiment; historical records and other projects are unchanged.'))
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
        ? planLabel('设定密度不变；修改面积会重新计算实际电流（mA），请看右侧条件摘要。', 'Current density stays fixed; changing area recalculates actual current (mA). Check the conditions summary on the right.')
        : planLabel('设定为实际电流（mA）；面积不参与换算。', 'Set actual current (mA); electrode area is not used for conversion.')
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
          planLabel('没有有效面积，不能换算电流密度。是否明确把现有数字作为新的绝对电流（mA）设定？该操作不是换算。', 'A valid area is required to convert current density. Explicitly reinterpret the existing numbers as new absolute current (mA) settings? This is not a conversion.'),
        )
      )
        throw Error(planLabel('保留电流密度输入，请填写有效面积', 'Current density input retained; enter a valid area.'))
      result = request.fields
    } else {
      result = await api('rebaseCurrent', { row: request, target })
    }
    if (
      tech !== request.tech ||
      currentEntryBasis !== request.currentBasis ||
      planConditions().area !== request.area
    )
      throw Error(planLabel('实验条件已变更，请重新选择电流单位', 'Experiment conditions changed; select the current unit again.'))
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
  if (k === 'step' && key === 'electrode') return planLabel('工作电极（旧方案）', 'Working electrode (legacy)')
  return planCatalogLabel(labelsByMethod[k]?.[key] || defs[key][0])
}
function rememberPlan() {
  if ($('inputs').childElementCount && edit < 0) drafts.set(tech, { ...row(), basis: currentBasis, automaticName: isAutomaticPlanName() })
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
          planLabel('参比换算条件未填写完整，无法把 RHE 数值换算为原始参比值。是否明确将现有电位数字作为新的原始参比设定？该操作不是换算。', 'Reference conversion conditions are incomplete; RHE values cannot be converted to the raw reference. Explicitly reinterpret the existing potentials as new raw-reference settings? This is not a conversion.'),
        )
      )
        throw Error(planLabel('保留 RHE 输入，请补齐参比换算条件', 'RHE input retained; complete the reference conversion conditions.'))
      result = request.fields
    } else {
      result = await api('rebase', { row: request, target })
    }
    if (
      tech !== request.tech ||
      currentBasis !== request.basis ||
      JSON.stringify(planConditions().ref) !== JSON.stringify(request.ref)
    )
      throw Error(planLabel('实验条件已更改，请重新选择输入标度', 'Experiment conditions changed; select the input scale again.'))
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
function planAcquisitionInfo(program) {
  const box = el('details', '')
  const labels = {
    'internal-resistor-only': planLabel('内置电阻', 'Internal resistor'),
    'external-we1-only': planLabel('WE1 模拟池', 'WE1 dummy'),
    'we1-dummy-only': planLabel('WE1 模拟池', 'WE1 dummy'),
    'detached-input-only': planLabel('断夹输入', 'Detached input'),
  }
  const matches = program.routes.filter(route => route.matches).map(route => labels[route.scope])
  const sample = program.samplePlan
  const heading = sample
    ? sample.matches
      ? program.method === 'PSA'
        ? planLabel('样品参数可审核 · 按仪器结束标记截止', 'Reviewable sample plan · device endpoint')
        : planLabel('样品参数可审核 · 最多 ', 'Reviewable sample plan · up to ') + sample.points + planLabel(' 点', ' points')
      : planLabel('样品参数暂不支持 · 查看原因', 'Unsupported sample settings · see why')
    : matches.length
    ? planLabel('参数匹配 · ', 'Settings match · ') + matches.join(' / ')
    : planLabel('仅预览 · 查看未匹配原因', 'Preview only · see why')
  box.append(el('summary', heading))
  const info = el('dl', '')
  info.className = 'planRecording'
  const add = (name, value) => info.append(el('dt', name), el('dd', value))
  add(planLabel('设计参数', 'Editor'), program.method + ' · ' + program.fieldCount + planLabel(' 项', ' fields'))
  const encoding = program.encoding === 'primary'
    ? planLabel('已生成 · 槽位 ', 'Encoded · slot ') + program.primarySlots.join(' / ')
    : ['calibration', 'calibration-required'].includes(program.encoding)
      ? planLabel('待本机标定', 'Calibration needed')
      : planLabel('未映射', 'Unmapped')
  add(planLabel('原厂主请求', 'Primary request'), encoding)
  if (program.readout === 'buffered') {
    add(planLabel('读数方式', 'Readout'), planLabel('仪器缓冲后回读', 'Instrument buffer'))
    add(planLabel('缓冲上限', 'Buffer capacity'), program.bufferPoints.toLocaleString() + planLabel(' 点', ' points'))
  }
  if (program.method === 'HMV' && program.rotationTableWords) {
    const rpm = value => Number(value.toPrecision(6))
    add(planLabel('目标转速范围', 'Target rotation range'), rpm(program.rotationMinRPM) + ' – ' + rpm(program.rotationMaxRPM) + ' rpm')
    add(planLabel('调制计划', 'Modulation'), program.rotationTableWords + planLabel(' 个设定值/周期 · 每步 ', ' settings/cycle · ') + program.periodCount + planLabel(' 周期', ' cycles/step'))
  }
  if (program.method === 'PSA' && program.ending === 'device-tagged-end') {
    add(planLabel('原始参比电位', 'Original reference'), program.depositionV + ' → ' + program.endpointV + ' V')
    add(planLabel('沉积时长', 'Deposition'), program.depositionSeconds + ' s')
    add(planLabel('溶出电流幅值与间隔', 'Stripping magnitude and interval'), program.strippingCurrentMA + ' mA · ' + Number((program.strippingIntervalSeconds * 1000).toPrecision(9)) + ' ms')
    add(planLabel('溶出截止', 'Stripping end'), planLabel('仪器结束包 · 仅预览 ', 'Device end marker · preview only ') + program.previewOnlySeconds + ' s')
  }
  if (sample) {
    add(planLabel('样品测量', 'Sample measurement'), sample.matches
      ? planLabel('请在样品测量区核对接线与保护', 'Check connection and limits in Sample measurement')
      : sample.reason)
    box.append(info)
    return box
  }
  add(planLabel('台架检查', 'Fixture checks'), matches.length ? matches.join(' / ') : planLabel('暂无匹配驱动', 'No matching driver'))
  const evidence = {
    'editor-we1': program.method === 'HMV'
      ? planLabel('WE1 零转速正反向及重开', 'WE1 both directions at 0 rpm and reopen')
      : planLabel('WE1 方案采集及重开', 'WE1 editor run and reopen'),
    'fixed-detached': planLabel('仅断夹检查', 'Detached test only'),
  }
  add(planLabel('本方法实测', 'Method tested'), evidence[program.methodEvidence] || planLabel('待验证', 'Pending'))
  box.append(info)
  for (const message of [program.reason, program.required, program.routeError, ...program.notes]) {
    if (message) box.append(el('p', message))
  }
  for (const route of program.routes) {
    if (!route.matches) box.append(el('p', labels[route.scope] + ' · ' + route.reason))
  }
  box.append(el('p', planLabel(
    '这里仅列出台架验证范围。样品驱动状态见样品测量区。',
    'Fixture results cover selected settings only. See Sample measurement for driver status.',
  )))
  return box
}

function samplePreparation(nominal) {
  const info = el('dl', '')
  info.className = 'planRecording'
  const add = (zh, en, value) => info.append(el('dt', planLabel(zh, en)), el('dd', value))
  const number = value => String(Number(value.toPrecision(12)))
  const unit = (value, suffix) => number(value) + ' ' + suffix
  if (nominal.cutoff) {
    add('实际恒电位（原始参比）', 'Hold potential (raw reference)', unit(nominal.setpointV, 'V'))
    const cutoff = nominal.cutoff
    add('采集截止目标', 'Acquisition cutoff target', unit(cutoff.timeS, 's') +
      (cutoff.chargeC == null
        ? ''
        : planLabel(' 或 |Q| ≥ ', ' or |Q| ≥ ') + unit(cutoff.chargeC, 'C') + planLabel('（先达到）', ' (whichever comes first)')))
  } else {
    if (nominal.openCircuitCenter)
      add('实测开路电位居中 · 扫描跨度', 'Span centered on measured OCP', unit(Math.abs(nominal.openCircuitSpanV), 'V'))
    else add('实际起点 → 最终终点（原始参比）', 'Start → final endpoint (raw reference)', unit(nominal.startV, 'V') + ' → ' + unit(nominal.endV, 'V'))
    if (nominal.segments != null)
      add('设定扫描下限 / 上限（原始参比）', 'Configured lower / upper sweep limits (raw reference)', unit(nominal.lowV, 'V') + ' / ' + unit(nominal.highV, 'V'))
    add('起始扫描方向', 'Initial scan direction', nominal.direction === 'increasing'
      ? planLabel('正向（电位升高）', 'Increasing potential')
      : planLabel('反向（电位降低）', 'Decreasing potential'))
    add('扫速 · 步长', 'Scan rate · increment', unit(nominal.scanRateVPerS * 1000, 'mV/s') + ' · ' + unit(nominal.stepV * 1000, 'mV'))
  }
  add('名义采样间隔', 'Nominal sample interval', unit(nominal.intervalS, 's'))
  add('名义采集时间上限（不含静置）', 'Nominal acquisition limit (excluding quiet time)', unit(nominal.acquisitionDurationS, 's'))
  add('静置 · 总时长上限', 'Quiet time · total time limit', unit(nominal.quietS, 's') + ' · ' + unit(nominal.durationS, 's'))
  add('名义点数上限（每通道）', 'Nominal point limit (per channel)', nominal.sampleCount.toLocaleString())
  return info
}

function planReport(d) {
  const box = $('notes')
  const extra = el('div', '')
  extra.className = 'planInfo'
  if (legacyFields) {
    const old = el('details', '')
    old.append(el('summary', planLabel('旧版参数 · 请核对', 'Legacy parameters · review required')))
    for (const [key, value] of Object.entries(legacyFields))
      old.append(el('p', (planCatalogLabel(defs[key]?.[0] || key)) + '　' + value))
    extra.append(old)
  }
  if (d.nativeProgram) extra.append(planAcquisitionInfo(d.nativeProgram))
  if (d.coordinateAudit) {
    const audit = d.coordinateAudit
    const summary = el('details', '')
    summary.open = Boolean(d.samplePreparation)
    summary.append(el('summary', planLabel('实际设定与默认显示标度（仅预览）', 'Physical setpoints and default display scales (preview only)')))
    if (d.samplePreparation) {
      summary.append(samplePreparation(d.samplePreparation))
      summary.append(el('p', planLabel('此处仅预览计划，尚未检查接线、量程和保护条件。', 'Plan preview only. Wiring, range and limits have not been checked.')))
    }
    summary.append(el('p', audit.referenceOffsetV == null
      ? planLabel('参比条件未完整：原始电位，不推断 RHE。', 'Reference incomplete: original volts, no inferred RHE.')
      : planLabel('E_RHE = E_raw + ', 'E_RHE = E_raw + ') + audit.referenceOffsetV.toPrecision(8) + ' V'))
    summary.append(el('p', (audit.displayCurrentBasis === 'density'
      ? planLabel('默认按记录的面积显示电流密度。', 'Default display uses the recorded area for current density.')
      : planLabel('没有面积：默认绝对电流。', 'No area: default absolute current.')) +
      planLabel(' 以下为原始参比及绝对电流设定，不代表已获真实样品采集授权。', ' Below are raw-reference and absolute-current setpoints, not authorization for sample acquisition.')))
    const resolved = el('dl', '')
    resolved.className = 'planRecording'
    for (const [key, value] of Object.entries(audit.operationalPlan.fields)) {
      if (String(value).trim() === '') continue
      resolved.append(el('dt', planCatalogLabel(defs[key]?.[0] || key)), el('dd', String(value)))
    }
    if (d.samplePreparation) {
      const all = el('details', '')
      all.append(el('summary', planLabel('完整原始参比参数', 'All raw-reference settings')), resolved)
      summary.append(all)
    } else summary.append(resolved)
    extra.append(summary)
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
        (d.stopCondition?.timeLimitS != null ? planLabel('最多预览记录 ', 'Preview limit: ') : planLabel('预计记录 ', 'Expected: ')) +
          d.samples.toLocaleString('zh-CN') +
          (d.recording.length ? planLabel(' 点', ' points') : planLabel(' 点 / 通道', ' points / channel')),
      ),
    )
  if (d.phases.length) {
    const phases = el('details', '')
    phases.open = d.phases.length <= 6
    const summary = el('summary', planLabel('时序 · ' + d.phases.length + ' 个阶段', 'Timing · ' + d.phases.length + ' phases'))
    phases.append(summary)
    for (const [title, sec, desc, count] of d.phases) {
      const div = el('div', '')
      div.append(
        el('b', title),
        el('span', (sec == null ? planLabel('由测量决定', 'Determined by measurement') : time(sec)) + (count > 1 ? ' × ' + count : '')),
      )
      if (desc) div.append(el('small', desc))
      phases.append(div)
    }
    extra.append(phases)
  }
  if (d.nativeLongItAudit) {
    const a = d.nativeLongItAudit
    const detail = el('details', '')
    detail.open = true
    detail.append(el('summary', planLabel('24 小时 i-t · 离线核对', '24 h i-t · offline verification')))
    detail.append(el('p', planLabel('点数 ', 'Points ') + a.plannedCount.toLocaleString() + planLabel(' · 模式5 · 5字节读数 · 除数 ', ' · Mode 5 · 5-byte readings · Divider ') + a.adcDivider))
    if (a.chargeRequested) {
      detail.append(el('p', planLabel('设有电量截止，实际点数可能更少。此阈值未按 24 小时方案验证。', 'A charge cutoff can reduce the number of readings. This threshold has not been verified for the 24 h plan.')))
    } else if (a.syntheticVltRawRoundTrip) {
      detail.append(el('p', planLabel('合成数据已逐点核对原厂计算结果。VLT 重开保留全部原码。', 'Synthetic data matched the native calculations point by point. The reopened VLT retained every raw word.')))
    }
    detail.append(el('p', planLabel('真机长时采集、停止和故障恢复待验证。此方案仅供预览。', 'Long runs, stop and recovery on hardware are pending verification. This plan is preview only.')))
    extra.append(detail)
  }
  for (const msg of d.notes) extra.append(el('p', msg))
  extra.append(el('small', planLabel('600E 系列手册 · PDF 第 ' + d.page + ' 页', '600E series manual · PDF page ' + d.page)))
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
  text('detail', planDetails === 'zoom' ? planLabel('看全程', 'Full duration') : tech === 'hmv' ? planLabel('看转速', 'Rotation rate') : planLabel('看局部', 'Detail'))
}

function refreshPlanningLabels({ includeSequence = true } = {}) {
  if (typeof methods === 'undefined' || !methods?.[tech] || !$('inputs')) return
  const keys = methods[tech][1]
  for (const key of keys) {
    const node = $('field_' + key)
    if (!node) continue
    const label = document.querySelector('label[for="' + node.id + '"]')
    if (label) label.textContent = fieldName(tech, key)
    if (node.tagName === 'SELECT') {
      const known = new Map(
        planChoices(choices[key] || [], tech, key, node.value).map(([value, label]) => [String(value), label]),
      )
      for (const option of node.options) {
        const caption = known.get(option.value)
        if (caption !== undefined) option.textContent = caption
        else if ([
          option.value + ' · 待核对',
          option.value + ' · Review required',
        ].includes(option.textContent)) {
          // A legacy preset may have an unrecognized value. Its value and
          // the review requirement survive switching in both directions.
          option.textContent = option.value + planLabel(' · 待核对', ' · Review required')
        }
      }
    }
    if (['charge', 'endE', 'beGuard', 'beRunTime', 'psaGuard'].includes(key)) node.placeholder = planLabel('选填', 'Optional')
    if (key === 'psaGuard') {
      node.title = planLabel('只计溶出阶段，按采样间隔的整数倍填写。留空按记录容量保护。未收到结束标记时停止并保留未完成记录。', 'Stripping only. Use whole sampling intervals. Blank uses the recording capacity. No end marker leaves the record incomplete.')
    }
    if (key === 'beRunTime') {
      node.title = planLabel('10 至 100,000,000 s。只计正式电解，从首个完整窗起逐窗判断，留空不按时间截止。', '10 to 100,000,000 s. Main stage only, checked after each full window. Blank disables the timed endpoint.')
    }
    if (key === 'beGuard') {
      node.title = planLabel('普通样品留空时，已设运行时间则按预计截止窗保护，否则取记录容量和原默认 500,000 s 的较小值。台架自检留空按 20 点保护。保护时长需填完整采样间隔的整数倍。未达到设定截止条件时停止并保留未完成记录。', 'Blank uses the predicted timed window or, without a run time, the lesser of recording capacity and the original 500,000 s default. Bench checks default to 20 readings. Use a whole number of intervals. The duration guard stops with an incomplete record if no endpoint is met.')
    }
    if (key === 'charge') {
      node.placeholder = planLabel('留空不设限', 'Blank for no limit')
      node.title = planLabel('主机逐点累积有符号电量，绝对值达到此值即请求停止。真实样品电量截止尚未实测，运行能力以样品驱动审核为准。', 'The host sums signed charge and requests a stop when its magnitude reaches this limit. Real sample cutoff has not been validated. Actual capability depends on the sample driver review.')
    }
    if (tech === 'eis' && ['ppd', 'avgHigh', 'avgLow', 'sens'].includes(key)) {
      node.title = planLabel('输入一个共用值，或打开分频段设置。', 'Enter a common value or open Frequency bands.')
      if (key === 'ppd' && $('editFrequencyBands')) {
        $('editFrequencyBands').textContent = planLabel('分频段设置…', 'Frequency bands…')
      }
    }
    if (['steps', 'currents', 'sequence'].includes(key)) {
      node.title = planLabel('可直接编辑，或打开表格', 'Edit directly or open the table')
      const button = node.parentElement.querySelector('.editSteps')
      if (button) button.textContent = planLabel('编辑分步表', 'Edit step table')
    }
  }
  const extra = $('extraSettings')
  if (extra) {
    const summary = extra.querySelector('summary')
    const caption = summary?.querySelector('small')
    const textNode = Array.from(summary?.childNodes || []).find(node => node.nodeType === 3)
    if (textNode) textNode.nodeValue = planLabel('更多采集参数', 'More acquisition parameters')
    if (caption) {
      const names = keys.filter(key => extra.contains($('field_' + key))).map(key => fieldName(tech, key).split(' /')[0])
      caption.textContent = names.slice(0, 3).join(' · ') + (names.length > 3 ? ' …' : '')
    }
  }
  const remember = $('rememberPlanConditions')
  if (remember) {
    remember.textContent = planLabel('记住本次实验条件', 'Remember these conditions')
    remember.title = planLabel('将当前参比、pH、温度、面积和输入标度记为下次新实验的条件', 'Remember the current reference, pH, temperature, area and input scale for the next new experiment')
    const label = remember.parentElement.querySelector('label')
    if (label) label.textContent = planLabel('常用条件', 'Common conditions')
  }
  const cutoff = $('inputs').querySelector('.cutoffNote')
  if (cutoff) cutoff.textContent = tech === 'it'
    ? planLabel('时长和累计电量截止可同时设置。运行时须核对实际驱动是否支持电量截止。', 'Duration and accumulated charge cutoff can both be set. The acquisition driver must support the selected charge limit.')
    : planLabel('正式段逐窗判断运行时间、电流比和电量，任一达到即截止。预览时长和保护上限分开设置。', 'The first run-time, current-ratio or charge limit reached at a complete main-stage window ends the run. Preview duration and guard are separate.')
  const current = $('currentBasis')
  if (current) {
    const label = current.parentElement.querySelector('label')
    if (label) label.textContent = planLabel('电流输入', 'Current input')
  }
  labelCurrentFields()
  syncConfirmedPlanConditions()
  if (typeof refreshReferenceLabels === 'function') refreshReferenceLabels()
  if (includeSequence && typeof refreshSequenceLabels === 'function') refreshSequenceLabels()
  if (typeof refreshSampleEntry === "function") void refreshSampleEntry()
  // The bench check labels are known controls, never firmware-provided output.
  const bench = $('benchStart')
  if (bench) {
    bench.textContent = tech === 'ocp'
      ? planLabel('开路输入检查…', 'Open-circuit input check…')
      : tech === 'ecn'
        ? planLabel('ECN · 断夹电流检查…', 'ECN · disconnected-clips current check…')
        : code(tech) + (resistorChecks.includes(code(tech))
          ? planLabel(' · 内置电阻检查…', ' · Internal resistor check…')
          : planLabel(' · WE1 检查…', ' · WE1 check…'))
    bench.title = benchLimits[code(tech)]?.title || planLabel('查看可用的独立检查与接线要求。不会发送左侧实验参数。', 'View available independent checks and wiring requirements. Experiment parameters on the left will not be sent.')
  }
}

