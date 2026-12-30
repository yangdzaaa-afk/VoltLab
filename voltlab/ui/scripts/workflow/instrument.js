'use strict'

const we1Bench = {
  'i-t': '恒电位 ±5 mV，每 20 ms 采样，共 100 点。',
  CPCR: '从 0 扫到 ±10 µA，速率 5 µA/s，每 20 ms 采样。',
  ISTEP: '依次施加 ±10 µA、反向电流和 0，每段 0.5 s。',
  CP: '±10 µA 交替，每段 0.5 s，每 20 ms 采样。正向从阴极段开始。',
  BE: '恒电位 ±5 mV，持续 2 s，每 100 ms 采样。',
  PSA: '±10 mV 沉积 0.5 s，恒流溶出至反向电位。沉积和溶出分开保存。',
  HMV: '0 至 ±12 mV，每步 1 mV，共 12 点。RDE 设为零转速，调制为零。',
}

function setBenchPorts(info, target, port, preferred = '') {
  const ports = target.value === 'local' ? info.ports : info.remote?.available ? [info.remote.port] : []
  port.replaceChildren(new Option(ports.length ? '选择端口' : '未连接', ''), ...ports.map(p => new Option(p, p)))
  if (ports.includes(preferred)) port.value = preferred
  else if (ports.length === 1) port.value = ports[0]
}

function benchPortBlocked(info, target, port) {
  return target.value === 'local' && (info.blockedPorts || []).includes(port.value)
}

function benchPortIssue(info, target, port) {
  if (benchPortBlocked(info, target, port)) return '工作站正在使用，或上次退出未确认。' +
    '请现场核对。若上次退出未确认，验收人员需按接线对应的恢复步骤操作。'
  if (port.value) return ''
  if (target.value === 'remote') return info.remote?.issue || '远程验收端口未确认，请重新检测。'
  return info.ports.length ? '请选择设备管理器中对应的 CP210x 端口。'
    : '未发现可用的 CP210x。请检查工作站供电和 USB 连接，再点重新检测。'
}

// Pending methods have no device fields. They can enter an offline trial
// without enumerating a port or launching the station helper.
function showMethodLimit(pane, choose, row, detail) {
  pane.className = 'benchPending'
  const key = choose.value
  const status = el('section', '')
  status.id = 'benchLimit'
  status.append(el('strong', detail.title), el('p', detail.why))
  const scope = el('div', '')
  scope.append(el('b', '离线试读'), el('p', detail.trial))
  const footer = el('div', '')
  footer.className = 'benchActions'
  const trial = btn(key === code(tech) ? '按本次设定试读 ' + key : '试读 ' + key + ' 示例', () => signalInput.open(key))
  trial.className = 'primary'
  trial.id = 'benchTry'
  const note = el('span', '合成数据，不连接仪器')
  const bench = btn('运行 WE1 固定检查…', () => instrumentDialog('WE1/' + key))
  footer.append(note, bench, trial)
  choose.onchange = () => guard(() => instrumentDialog(choose.value))
  pane.replaceChildren(row, status, scope, footer)
}

async function instrumentDialog(initial = code(tech)) {
  if (playing || watching) throw Error('请先结束当前记录或目录监测')
  const pane = el('div', '')
  pane.id = 'benchPane'
  dialog('工作站检查', [pane])
  const types = {
    OCPT: '开路电位',
    ECN: '断夹检查 · 电流噪声',
    ZERO: '硬件自检 · 零偏',
    SENSE: '硬件自检 · 首档灵敏度',
    CAL: '查看标定记录 · 只读',
    'i-t': '计时电流',
    CA: '计时电流 · 阶跃',
    CC: '计时电量',
    STEP: '多电位阶跃',
    IPAD: '积分脉冲安培检测',
    FTACV: '傅里叶交流伏安',
    SSF: '扫描与阶跃',
    CV: '循环伏安',
    LSV: '线性扫描伏安',
    SCV: '阶梯伏安',
    TAFEL: 'Tafel 扫描',
    DPV: '差分脉冲伏安',
    NPV: '常规脉冲伏安',
    SWV: '方波伏安',
    DNPV: '差分常规脉冲伏安',
    DPA: '差分脉冲电流',
    DDPA: '双差分脉冲电流',
    TPA: '三脉冲电流',
    ACV: '交流伏安',
    SHACV: '二次谐波交流伏安',
    IMP: '交流阻抗 · 扫频',
    IMPE: '定频阻抗 · 电位扫描',
    IMPT: '定频阻抗 · 时间跟踪',
  }
  const identify = (node, id) => {
    node.id = 'bench' + id
    return node
  }
  function field(label, node) {
    const r = line(label, node)
    r.firstChild.htmlFor = node.id
    return r
  }
  const diagnostics = ['CAL', 'ZERO', 'SENSE']
  const choose = identify(select([]), 'Method')
  const addGroup = (label, entries, prefix = '') => {
    const section = document.createElement('optgroup')
    section.label = label
    for (const name of entries) {
      const title = types[name] || methods[Object.keys(methods).find(k => code(k) === name)]?.[0]
      section.append(new Option(diagnostics.includes(name) ? title : name + '　' + title, prefix + name))
    }
    choose.append(section)
  }
  addGroup('断夹输入', ['OCPT', 'ECN'])
  addGroup('内置 1 kΩ 电阻', resistorChecks)
  addGroup('外接 WE1 模拟电解池', Object.keys(we1Bench), 'WE1/')
  addGroup('仪器自检', diagnostics)
  addGroup('方法说明与离线试读', Object.keys(benchLimits))
  choose.value = initial
  if (!choose.value) throw Error('请核对当前方法，未读取端口')
  if (initial.startsWith('WE1/')) {
    await showWe1Bench(pane, choose, field, initial.slice(4))
    return
  }
  if (Object.hasOwn(benchLimits, initial)) {
    showMethodLimit(pane, choose, field('检查方法', choose), benchLimits[initial])
    return
  }
  pane.append(el('p', '正在读取可用端口…'))
  const info = await api('instrumentInfo')
  if (!pane.isConnected || !$('box').open) return
  const head = el('div', '')
  head.className = 'benchHead'
  const detect = identify(btn('重新检测', redetect), 'Detect')
  detect.title = '只更新连接状态，保留本次填写的程序'
  head.append(el('strong', 'CHI660E'), el('span', '固件 22.02　·　115200 baud　·　50 Hz'), detect)
  const target = identify(select([['local', info.target], ...(info.remote ? [['remote', '实验电脑 USB · 远程验收']] : [])]), 'Target')
  const port = identify(select([]), 'Port')
  const dt = identify(select([]), 'Interval')
  const duration = identify(el('input', ''), 'Duration')
  duration.type = 'number'
  duration.min = '0'
  duration.step = 'any'
  duration.value = tech === 'ocp' ? fields().duration : '5'
  const numbers = (values, unit) => select(values.map((v) => [String(v), v + ' ' + unit]))
  const noiseSeconds = identify(numbers(info.noiseCurrent.durations, 's'), 'NoiseDuration')
  const noiseDT = identify(select(info.noiseCurrent.intervals.map((v) => [v, v * 1000 + ' ms'])), 'NoiseInterval')
  noiseDT.value = '0.25'
  const level = identify(numbers(info.internal.levels, 'mV'), 'Level')
  level.value = '0'
  const amplitude = identify(select([]), 'Amplitude')
  const hold = identify(numbers(info.internal.holds, 'ms'), 'Hold')
  hold.value = '1000'
  const segments = identify(select([['2', '双阶跃'], ['1', '单阶跃']]), 'Segments')
  const polarity = identify(select([['up', '先正向'], ['down', '先负向']]), 'Polarity')
  const width = identify(select(info.internal.widths.map((v) => [String(v), '±' + v + ' mV'])), 'Width')
  const rate = identify(numbers(info.internal.rates, 'mV/s'), 'Rate')
  rate.value = '20'
  const direction = identify(select([['up', '先正扫'], ['down', '先负扫']]), 'Direction')
  const pulseWidth = identify(select(info.internal.pulseWidths.map((v) => [String(v), '±' + v + ' mV'])), 'PulseWidth')
  const period = identify(select([]), 'Period')
  const hz = (v) => v >= 1000 ? +(v / 1000).toFixed(3) + ' kHz' : +v.toFixed(2) + ' Hz'
  const bands = new Map()
  for (const v of info.internal.bands) {
    const key = v.high + '-' + v.low
    if (!bands.has(key)) bands.set(key, [])
    bands.get(key).push(v)
  }
  const band = identify(select([...bands].map(([key, [v]]) => [key, hz(v.high) + ' → ' + hz(v.low)])), 'Band')
  const sampling = identify(select([]), 'Density')
  const sweep = () => bands.get(band.value).find((v) => v.density === +sampling.value)
  function selectBand() {
    const values = bands.get(band.value)
    const prev = +sampling.value
    sampling.replaceChildren(...values.map((s) => new Option(s.density + ' 点 / 十倍频程', s.density)))
    if (values.some((s) => s.density === prev)) sampling.value = String(prev)
  }
  const plot = identify(select([
    ['raw', 'Nyquist · 复平面'], ['bode', 'Bode · 幅值'], ['phase', 'Bode · 相位'], ['negative', 'Bode · 负相位'],
  ]), 'Plot')
  const ddpaPlot = identify(select([['raw', '单路电流'], ['pulsePairs', '两组差值']]), 'PairPlot')
  const ipadPlot = identify(select([['raw', '积分平均电流'], ['pulseCharge', '采样窗与整周期电量']]), 'IpadPlot')
  const timePlot = identify(select([
    ['raw', '电流'], ['chargeTime', '累积电量'], ['currentRatio', '电流比'],
  ]), 'TimePlot')
  const probeFrequency = identify(select(info.internal.probeFrequencies.map((v) => [String(v), (v / 1000) + ' kHz'])), 'ProbeFrequency')
  const probeStep = identify(numbers(info.internal.probeSteps, 'mV'), 'ProbeStep')
  const probeCount = identify(numbers(info.internal.probeCounts, '点'), 'ProbeCount')
  const frequency = identify(numbers(info.internal.frequencies, 'Hz'), 'Frequency')
  const ft = info.internal.fourier
  const ftBias = identify(select(ft.widths.flatMap((w) => [[String(w), '+' + w + ' mV'], [String(-w), '−' + w + ' mV']])), 'FtEnd')
  const ftScan = identify(select([['2', '往返扫描'], ['1', '单向扫描']]), 'FtScan')
  const ftHz = identify(numbers(Object.keys(ft.rates), 'Hz'), 'FtHz')
  const ftSamples = identify(select([]), 'FtSamples')
  const ftPlot = identify(select([
    ['all', '1–6 次谐波'], ['joint', '1–6 次 · 联合拟合'], ['h1', '基波'], ['spectrum', '频谱'], ['dc', '直流分量'],
    ['rms', '交流有效值'], ['raw', '原始电流'],
  ]), 'FtPlot')
  ftHz.value = '5'
  function ftGrid() {
    const last = +ftSamples.value || 128
    const options = ft.rates[ftHz.value]
    ftSamples.replaceChildren(...options.map((k) => new Option(k + ' 点 · ' + k * +ftHz.value + ' 点/s', String(k))))
    if (options.includes(last)) ftSamples.value = String(last)
  }
  const channel = identify(select([]), 'Channel')
  const phaseWidth = identify(numbers(info.internal.phaseWidths, 'mV'), 'PhaseWidth')
  const phase = identify(numbers(info.internal.phaseMs, 'ms'), 'Phase')
  const cycles = identify(numbers(info.internal.cycleCounts, '次'), 'Cycles')
  cycles.value = '10'
  phase.value = '100'
  const ssf = sweepStepEditor(info.internal.ssf, reset)
  const program = stepProgramEditor(info.internal.stepProgram, reset)
  const ipad = integratedProgramEditor(info.internal.ipad, reset)
  const settings = el('div', '')
  settings.className = 'benchSettings'
  const summary = identify(el('output', ''), 'Plan')
  const description = identify(el('p', ''), 'Detail')
  const issueRow = identify(el('p', ''), 'Issue')
  issueRow.setAttribute('role', 'status')
  const confirm = el('label', '')
  const isolated = identify(el('input', ''), 'Isolated')
  isolated.type = 'checkbox'
  confirm.className = 'benchVerify'
  confirm.append(isolated, el('span', '端口正确、仪器空闲，电极夹已脱离电解池'))
  const report = identify(el('div', ''), 'ZeroReport')
  const feedback = identify(el('output', ''), 'Value')
  feedback.setAttribute('aria-live', 'polite')
  const one = identify(btn('单次读数', () => begin(false)), 'Spot')
  const start = identify(btn('', () => begin(true)), 'Begin')
  start.className = 'primary'
  const footer = el('div', '')
  footer.className = 'benchActions'
  footer.append(one, start)
  const reference = $('kind').value === 'total'
    ? 'RHE 总偏移 ' + $('offset').value + ' V'
    : [$('kind').selectedOptions[0]?.textContent, 'pH ' + $('ph').value, $('temp').value + ' °C'].join(' · ')
  let busy = false
  let inspection = null
  const isStep = () => Object.hasOwn(info.internal.steps, choose.value)
  const isScan = () => info.internal.sweeps.includes(choose.value)
  const isPulse = () => Object.hasOwn(info.internal.pulses, choose.value)
  const isSpectral = () => info.internal.spectral.includes(choose.value)
  const isAlternating = () => info.internal.alternating.includes(choose.value)
  const isTimedPulse = () => info.internal.timed.includes(choose.value)
  function plan() {
    const method = choose.value
    if (method === 'ECN') {
      return { noiseCurrent: true, points: Math.round(+noiseSeconds.value / +noiseDT.value), interval: +noiseDT.value }
    }
    if (method === 'FTACV') {
      const frequency = +ftHz.value, period_points = +ftSamples.value
      return {
        internal: { method, frequency, period_points, width: Math.abs(+ftBias.value), up: +ftBias.value > 0, segments: +ftScan.value },
        interval: 1 / (frequency * period_points),
        points: ft.total,
        ...(ftPlot.value === 'raw' ? { plotMode: 'raw' }
          : ftPlot.value === 'joint' ? { plotMode: 'fourier', ftView: 'all', ftMethod: 'joint' }
          : { plotMode: 'fourier', ftView: ftPlot.value }),
      }
    }
    if (method === 'SSF') return ssf.plan()
    if (method === 'IPAD') return { ...ipad.plan(), plotMode: ipadPlot.value }
    if (method === 'STEP') {
      const { problem, ...data } = program.plan()
      return { ...data, plotMode: timePlot.value, ...(problem ? { problem } : {}) }
    }
    if (method === 'IMP') {
      const { low, high, density, points } = sweep()
      return { internal: { method, low, high, density }, points, interval: 1, plotMode: plot.value }
    }
    if (isSpectral()) {
      const timed = method === 'IMPT'
      const extra = timed ? { windows: +probeCount.value } : { step_mv: +probeStep.value, up: direction.value === 'up' }
      return {
        internal: { method, frequency: +probeFrequency.value, ...extra },
        points: timed ? +probeCount.value : 1 + 20 / +probeStep.value,
        interval: 1, channel: +channel.value,
      }
    }
    if (isAlternating()) {
      return {
        internal: { method, width: +width.value, frequency: +frequency.value, up: direction.value === 'up' },
        points: +width.value, interval: 0.2, channel: +channel.value,
      }
    }
    if (isTimedPulse()) {
      const parts = method === 'DDPA' ? 6 : 3
      return {
        internal: { method, width: +phaseWidth.value, phase_ms: +phase.value, cycles: +cycles.value, up: polarity.value === 'up' },
        points: +cycles.value,
        interval: parts * +phase.value / 1000,
        channel: method === 'TPA' ? 0 : +channel.value,
        plotMode: method === 'DDPA' ? ddpaPlot.value : 'raw',
      }
    }
    if (isPulse()) {
      return {
        internal: { method, width: +pulseWidth.value, period_ms: +period.value, up: direction.value === 'up' },
        points: 2 * +pulseWidth.value,
        interval: +period.value / 1000,
        channel: method === 'SWV' ? +channel.value : 0,
      }
    }
    if (isStep()) {
      return {
        internal: { method, width: +amplitude.value, hold_ms: +hold.value, segments: +segments.value, up: polarity.value === 'up' },
        points: 100 * +segments.value,
        interval: +hold.value / 100000,
        plotMode: method === 'CA' ? timePlot.value : 'raw',
      }
    }
    if (isScan()) {
      const span = +width.value
      const staircase = method === 'SCV'
      const up = direction.value === 'up'
      const step = staircase ? 4 : 1
      const points = (method === 'CV' ? 3 : 2) * span / step
      return {
        internal: { method, width: span, rate: +rate.value, up },
        points, interval: step / +rate.value,
      }
    }
    const points = Math.round(+duration.value / +dt.value)
    const internal = method === 'i-t' ? { method, mv: +level.value } : null
    return { points, interval: +dt.value, internal, plotMode: internal ? timePlot.value : 'raw' }
  }
  function validate() {
    const canUsePort = port.value && !benchPortBlocked(info, target, port)
    if (diagnostics.includes(choose.value)) {
      const cal = choose.value === 'CAL'
      const sense = choose.value === 'SENSE'
      summary.textContent = cal ? '4 档输入　·　4 档交流输出　·　高速计时电量' : '0 mV　·　6 档电流通道和 1 个电位通道'
      summary.classList.remove('invalid')
      if (sense) {
        summary.textContent = '1 µA/V 档　·　−8.1 和 −0.1 mV'
        explainSensitivity(description, inspection)
      } else if (cal) explainCalibration(description, inspection)
      else description.textContent = '检查内部读数在零输入时的偏差，判限 ±10 mV。不执行增益测试，不改写标定。通过后仍需单独核对接线。'
      one.hidden = one.disabled = true
      start.textContent = busy ? '正在检查…' : cal ? '读取标定' : sense ? '检查灵敏度' : '开始零偏检查'
      start.disabled = busy || !isolated.checked || !canUsePort
      choose.disabled = detect.disabled = busy
      target.disabled = busy || target.options.length < 2
      port.disabled = busy || port.options.length < 2
      isolated.disabled = busy || !canUsePort
      return
    }
    const p = plan()
    const max = p.internal ? 600 : 3000
    const seconds = p.seconds ?? +(p.points * p.interval).toFixed(6)
    const impedance = choose.value === 'IMP' || isSpectral()
    const valid = p.noiseCurrent ? info.noiseCurrent.intervals.includes(p.interval) && info.noiseCurrent.durations.includes(seconds)
      : ['STEP', 'IPAD', 'SSF', 'FTACV'].includes(choose.value) ? !p.problem : impedance || isAlternating() || isScan() || isStep() || isPulse() || isTimedPulse() || (p.points >= 2 && p.points <= max && seconds <= +duration.max &&
      Math.abs(+duration.value / p.interval - p.points) < 1e-6)
    const method = choose.value
    const load = p.noiseCurrent ? '断夹电流 · 100 µA/V' : p.internal ? '内置 1 kΩ 电阻' : '开路输入'
    summary.textContent = p.problem || (impedance
      ? load + '　·　' + p.points + ' 点　·　' + (method === 'IMP' ? '采集约 ' + sweep().estimate + ' 秒' : '约 2 秒 / 点')
      : valid
        ? load + '　·　' + seconds + ' s　·　' + p.points.toLocaleString() + ' 点'
      : '时长应为间隔的整数倍，2 至 ' + max + ' 点，最多 ' + duration.max + ' 秒。')
    summary.classList.toggle('invalid', !valid)
    let path = ''
    if (method === 'FTACV') {
      const seq = '0 → ' + ftBias.value + (ftScan.value === '2' ? ' → 0' : '')
      path = seq + ' mV，叠加 ' + ft.amplitude + ' mV 正弦波。共 ' + ft.total / +ftSamples.value + ' 个周期。'
      ftSamples.disabled = busy || ftSamples.options.length < 2
    } else if (method === 'SSF') {
      ssf.lock(busy)
      path = (p.internal.increment === 1 ? '每 1 mV 记录一个扫描点。' : '每个扫描点取 ' + p.internal.increment + ' 次读数的均值。') + '阶跃电量按段重新起算。'
    } else if (method === 'IPAD') {
      path = '每轮记录一个平均电流，另存过载检测读数。'
      ipad.lock(busy)
    } else if (method === 'STEP') {
      path = '初始 0 mV。每轮 ' + p.internal.levels.length + ' 段，按原始点计算分段均值和累积电量。'
      program.lock(busy)
    } else if (isStep()) {
      const v = p.internal.width * (p.internal.up ? 1 : -1)
      const sequence = [0, v, method === 'CC' ? 0 : -v].slice(0, 1 + p.internal.segments)
      path = sequence.join(' → ') + ' mV，每段 100 点，间隔 ' + (p.interval * 1000) + ' ms。'
    } else if (isScan()) {
      const v = p.internal.width * (p.internal.up ? 1 : -1)
      path = (method === 'CV' ? [0, v, -v] : [-v, v]).join(' → ') + ' mV，' +
        (method === 'SCV' ? '4' : '1') + ' mV / 点。'
    } else if (method === 'IMP') {
      const { first, last } = sweep()
      path = '图中频率 ' + hz(first) + ' → ' + hz(last) + '。直流 0 mV，正弦 5 mV。'
      path += p.internal.low < 100
        ? '首次载入波形约 12 秒。低频段保留两路相位累加值。'
        : '保存两路原码和合成器频率。'
    } else if (isSpectral()) {
      const dc = method === 'IMPT' ? '0 mV' : p.internal.up ? '−10 → 10 mV' : '10 → −10 mV'
      path = dc + '，叠加 5 mV 正弦波。同步保存阻抗、相位、实收时间和原始波形。'
    } else if (isAlternating()) {
      const v = p.internal.width * (p.internal.up ? 1 : -1)
      path = [-v, v].join(' → ') + ' mV，步长 2 mV，叠加 5 mV 正弦波。幅值、同相和正交同步保存。'
    } else if (isTimedPulse()) {
      const a = p.internal.width * (p.internal.up ? 1 : -1)
      const sequence = method === 'DDPA' ? [0, a, -a, 0, -a, a] : [0, a, -a]
      path = sequence.join(' → ') + ' mV。'
      path += method === 'DDPA' ? '每周期 4 路。' : method === 'TPA' ? '采第 3 步电流。' : '保存两次读数和差值。'
    } else if (isPulse()) {
      const v = p.internal.width * (p.internal.up ? 1 : -1)
      path = [-v, v].join(' → ') + ' mV，步长 1 mV'
      path += method === 'NPV' ? '，脉宽 50 ms。' : '，脉冲幅度 5 mV。'
      if (method === 'SWV') path += '三路同时保存。'
    } else if (p.internal) {
      path = '恒电位 ' + p.internal.mv + ' mV。'
    }
    const proof = info.internal.loadTests.includes(method)
    description.textContent = p.noiseCurrent
      ? '先检查七个零偏读数，再记录电流和噪声统计。电极夹保持断开，不施加激励波形。此处读数不能用于评价样品。'
      : p.internal
      ? path + (proof ? '先核对 1 kΩ 内阻响应和采集档零点。仅作自检，不换算 RHE。' : '不套用样品条件，不换算 RHE 或电流密度。')
      : '显示换算　' + reference + '。悬空读数不能作为样品电位。'
    one.hidden = !!p.internal || !!p.noiseCurrent
    one.disabled = busy || !isolated.checked || !canUsePort || one.hidden
    start.textContent = p.noiseCurrent ? '开始电流检查' : p.internal ? '开始内置电阻检查' : '开始连续采集'
    start.disabled = busy || !isolated.checked || !canUsePort || !valid
    for (const control of [choose, noiseDT, noiseSeconds, dt, duration, width, rate, direction, level, amplitude, hold, segments, polarity, pulseWidth, period, channel, phase, phaseWidth, cycles, frequency, band, sampling, plot, timePlot, probeFrequency, probeCount, probeStep, ftBias, ftScan, ftPlot, ftHz, detect]) control.disabled = busy
    sampling.disabled = busy || sampling.options.length < 2
    target.disabled = busy || target.options.length < 2
    if (method === 'SCV') rate.disabled = true
    port.disabled = busy || port.options.length < 2
    isolated.disabled = busy || !canUsePort
  }
  function reset() {
    inspection = null
    report.replaceChildren()
    isolated.checked = false
    feedback.textContent = ''
    validate()
  }
  function layout() {
    const method = choose.value
    if (method.startsWith('WE1/')) {
      isolated.checked = false
      return guard(() => instrumentDialog(method))
    }
    if (Object.hasOwn(benchLimits, method)) {
      isolated.checked = false
      start.disabled = one.disabled = true
      showMethodLimit(pane, choose, field('检查方法', choose), benchLimits[method])
      return
    }
    const rows = [field('检查方法', choose)]
    if (diagnostics.includes(method)) {
      settings.replaceChildren(...rows)
      reset()
      return
    }
    if (method === 'FTACV') {
      ftGrid()
      rows.push(field('扫描方式', ftScan), field('终点电位', ftBias), field('基频', ftHz), field('每周期', ftSamples), field('实时图', ftPlot))
    } else if (method === 'SSF') {
      rows.push(field('扫描增量', ssf.increment), field('阶跃采样', ssf.interval))
    } else if (method === 'IPAD') {
      rows.push(field('循环次数', ipad.cycles))
    } else if (method === 'STEP') {
      rows.push(field('采样间隔', program.interval), field('循环次数', program.cycles))
    } else if (isStep()) {
      const last = +amplitude.value
      const options = info.internal.steps[method]
      amplitude.replaceChildren(...options.map((v) => new Option(v + ' mV', String(v))))
      if (options.includes(last)) amplitude.value = String(last)
      rows.push(field('阶跃方式', segments), field('幅度', amplitude), field('每段时长', hold), field('第一段', polarity))
    } else if (isScan()) {
      if (method === 'SCV') rate.value = '20'
      rows.push(field('电位范围', width), field('扫速', rate), field('扫描方向', direction))
    } else if (method === 'IMP') {
      selectBand()
      rows.push(field('扫描频段', band), field('取点密度', sampling), field('实时图', plot))
    } else if (isSpectral()) {
      rows.push(field('正弦频率', probeFrequency))
      if (method === 'IMPE') rows.push(field('电位步长', probeStep), field('扫描方向', direction))
      else rows.push(field('采集点数', probeCount))
    } else if (isAlternating()) {
      rows.push(field('电位范围', width), field('正弦频率', frequency), field('扫描方向', direction))
    } else if (isTimedPulse()) {
      rows.push(field('幅度', phaseWidth), field('脉冲顺序', polarity), field('每步时长', phase), field('循环次数', cycles))
    } else if (isPulse()) {
      const square = method === 'SWV'
      const options = info.internal.pulses[method]
      const previous = +period.value
      period.replaceChildren(...options.map((v) => new Option(square ? 1000 / v + ' Hz' : v + ' ms', String(v))))
      period.value = options.includes(previous) ? String(previous) : '200'
      rows.push(field('电位范围', pulseWidth), field(square ? '频率' : '周期', period), field('扫描方向', direction))
    } else if (method === 'ECN') {
      rows.push(field('采样间隔', noiseDT), field('时长', noiseSeconds))
    } else {
      const current = dt.value || (tech === 'ocp' ? fields().dt : '')
      const it = method === 'i-t'
      const values = info.intervals.filter((v) => !it || v <= 0.5)
      dt.replaceChildren(...values.map((v) => new Option(v >= 1 ? v + ' s' : Math.round(v * 1000) + ' ms', String(v))))
      dt.value = values.includes(+current) ? String(+current) : '0.1'
      duration.max = it ? '30' : '300'
      if (it) rows.push(field('测试电位', level))
      rows.push(field('采样间隔', dt), field('时长 / s', duration))
    }
    if (method === 'DDPA') rows.push(field('实时图', ddpaPlot))
    if (method === 'IPAD') rows.push(field('实时图', ipadPlot))
    if (['i-t', 'CA', 'STEP'].includes(method)) {
      timePlot.options[2].disabled = timePlot.options[2].hidden = method !== 'i-t'
      if (method !== 'i-t' && timePlot.value === 'currentRatio') timePlot.value = 'raw'
      rows.push(field('实时图', timePlot))
    }
    const labels = info.internal.channels[method]
    if (labels) {
      channel.replaceChildren(...labels.map((s, i) => new Option(s, i)))
      rows.push(field('显示通道', channel))
    }
    if (method === 'SSF') {
      const form = el('div', '')
      form.className = 'programForm'
      form.append(...rows, ssf.preview)
      settings.replaceChildren(form, ssf.panel)
    } else if (method === 'IPAD') {
      const form = el('div', '')
      form.className = 'programForm'
      form.append(...rows, ipad.preview, ipad.caption)
      settings.replaceChildren(form, ipad.panel)
    } else if (method === 'STEP') {
      const form = el('div', '')
      form.className = 'programForm'
      form.append(...rows, el('p', '每段可设 −' + info.internal.stepProgram.maxMv + ' 到 ' + info.internal.stepProgram.maxMv + ' mV 的整数电位。时长按采样间隔的倍数填写。'))
      settings.replaceChildren(form, program.panel)
    } else settings.replaceChildren(...rows)
    reset()
  }
  async function redetect() {
    if (busy) return
    busy = true
    const current = target.value
    const previous = port.value
    port.replaceChildren(new Option('检测中…', ''))
    issueRow.textContent = current === 'remote' ? '正在连接实验电脑并检查 USB 端口…' : '正在读取可用端口…'
    reset()
    try {
      const fresh = await api('instrumentInfo', { target: current })
      if (!pane.isConnected || !$('box').open) return
      Object.assign(info, fresh)
      if (info.remote && target.options.length === 1) target.add(new Option('实验电脑 USB · 远程验收', 'remote'))
      setBenchPorts(info, target, port, previous)
      issueRow.textContent = benchPortIssue(info, target, port)
    } catch (e) {
      info.ports = []
      if (info.remote) info.remote = { available: false, issue: '检测失败，请重新检测。' }
      port.replaceChildren(new Option('未连接', ''))
      issueRow.textContent = e.message || '检测失败，请重新检测。'
    } finally {
      busy = false
      reset()
    }
  }
  target.onchange = () => guard(redetect)
  async function begin(series) {
    if (!pane.isConnected || !$('box').open || pane.classList.contains('benchPending') || !choose.value || Object.hasOwn(benchLimits, choose.value)) return
    validate()
    if (series ? start.disabled : one.disabled) return
    text('feedback', '')
    busy = true
    validate()
    try {
      const common = { target: target.value, port: port.value, confirmed: isolated.checked }
      if (diagnostics.includes(choose.value)) {
        report.replaceChildren()
        inspection = null
        if (choose.value === 'CAL') {
          feedback.textContent = '正在核对固件和读取标定…'
          inspection = await api('instrumentCalibration', common)
          showCalibration(report, inspection)
        } else if (choose.value === 'SENSE') {
          feedback.textContent = '正在检查零偏和首档灵敏度…'
          inspection = await api('instrumentSensitivity', common)
          showOffsets(report, inspection)
        } else {
          feedback.textContent = '正在核对固件、读取标定和测量零偏…'
          showOffsets(report, await api('instrumentOffsets', common))
        }
        feedback.textContent = ''
        return
      }
      if (!series) {
        feedback.textContent = target.value === 'remote' ? '正在连接实验电脑并读取…' : '正在读取…'
        const r = await api('instrumentSpot', common)
        feedback.textContent = '空载输入　' + (r.potential_V * 1000).toFixed(3) + ' mV' +
          (r.near_limit ? '　接近量程上限' : '') + '　·　端口已关闭'
        return
      }
      const last = { files, view, ...payload() }
      const reply = await api('instrumentStart', {
        ...common, ...plan(),
        options: { ref: ref(), area: $('area').value, paper: paper() },
      })
      await signalInput.present(reply, last, true)
    } catch (e) {
      feedback.textContent = ''
      throw e
    } finally {
      busy = false
      isolated.checked = false
      validate()
    }
  }
  port.onchange = () => { issueRow.textContent = benchPortIssue(info, target, port); reset() }
  level.onchange = width.onchange = rate.onchange = direction.onchange = reset
  amplitude.onchange = hold.onchange = segments.onchange = polarity.onchange = reset
  phase.onchange = phaseWidth.onchange = cycles.onchange = reset
  band.onchange = () => {
    selectBand()
    reset()
  }
  sampling.onchange = plot.onchange = timePlot.onchange = reset
  probeFrequency.onchange = probeStep.onchange = probeCount.onchange = reset
  frequency.onchange = period.onchange = channel.onchange = pulseWidth.onchange = reset
  ftHz.onchange = () => { ftGrid(); reset() }
  ftSamples.onchange = ftScan.onchange = ftBias.onchange = ftPlot.onchange = reset
  duration.oninput = dt.onchange = noiseDT.onchange = noiseSeconds.onchange = reset
  isolated.onchange = validate
  choose.onchange = layout
  const link = el('div', '')
  link.className = 'benchLink'
  link.append(target, port)
  pane.replaceChildren(head, field('连接', link), issueRow, settings, summary, description, report, confirm, feedback, footer)
  link.previousElementSibling.htmlFor = target.id
  layout()
  setBenchPorts(info, target, port)
  issueRow.textContent = benchPortIssue(info, target, port)
  validate()
}

async function showWe1Bench(pane, choose, field, method) {
  const methodRow = field('检查方法', choose)
  pane.replaceChildren(methodRow, el('p', '正在检查 USB 连接…'))
  choose.onchange = () => guard(() => instrumentDialog(choose.value))
  const info = await api('instrumentInfo')
  if (!pane.isConnected || !$('box').open) return
  const locate = (node, id) => { node.id = 'benchWE1' + id; return node }
  const target = locate(select([['local', '本机 USB'], ...(info.remote ? [['remote', '实验电脑 USB · 远程验收']] : [])]), 'Target')
  const port = locate(select([]), 'Port')
  const direction = locate(select([['up', '正向'], ['down', '反向']]), 'Direction')
  const segments = locate(select([1, 2, 3, 4].map(n => [String(n), n + ' 段'])), 'Segments')
  segments.value = '2'
  const check = (id, message) => {
    const row = el('label', '')
    row.className = 'benchVerify'
    const box = locate(el('input', ''), id)
    box.type = 'checkbox'
    row.append(box, el('span', message))
    return [row, box]
  }
  const [wiring, connected] = check('Connected', '已核对端口。仪器空闲，只接 WE1 模拟电解池，黑色感测夹悬空。')
  const [rde, disconnected] = check('RDE', '背面两个 RDE 接口均空置。')
  const issue = locate(el('p', ''), 'Issue')
  issue.setAttribute('role', 'status')
  const blocked = () => benchPortBlocked(info, target, port)
  const head = el('div', '')
  head.className = 'benchHead'
  const detect = btn('重新检测', redetect)
  head.append(el('strong', 'CHI660E'), el('span', '固件 22.02 · WE1 模拟电解池'), detect)
  let busy = false
  const start = locate(btn('开始 WE1 检查', async () => {
    if (busy || !valid() || !pane.isConnected || !$('box').open) return
    busy = true
    valid()
    const last = { files, view, ...payload() }
    try {
      const reply = await api('instrumentWe1Start', {
        target: target.value, port: port.value, method, reverse: direction.value === 'down',
        we1Connected: connected.checked, rdeDisconnected: method === 'HMV' && disconnected.checked,
        ...(method === 'CP' ? { cpSegments: +segments.value } : {}), options: { paper: paper() },
      })
      await signalInput.present(reply, last, true)
    } finally {
      busy = false
      reset()
    }
  }), 'Begin')
  const recover = locate(btn('恢复工作站空闲', async () => {
    if (busy || !blocked() || !connected.checked) return
    if (!window.confirm('请确认你已给工作站断电再开机，且仍然只接 WE1 模拟电解池。继续后只发空闲指令。')) return
    busy = true
    valid()
    try {
      const result = await api('instrumentWe1Recover', { port: port.value, powerCycled: true, we1Connected: true })
      if (result.ok) {
        info.blockedPorts = (info.blockedPorts || []).filter(p => p !== port.value)
        issue.textContent = '已发送空闲序列并关闭串口。请重新核对接线再开始。'
      } else {
        issue.textContent = '仍未确认空闲。' + result.error
      }
    } finally {
      busy = false
      reset()
    }
  }), 'Recover')
  start.className = 'primary'
  function valid() {
    const ready = !!port.value && !blocked() && connected.checked && (method !== 'HMV' || disconnected.checked)
    start.disabled = busy || !ready
    recover.hidden = !blocked()
    recover.disabled = busy || !connected.checked
    start.textContent = busy ? '正在启动…' : '开始 WE1 检查'
    for (const node of [detect, choose, target, direction, segments, connected, disconnected]) node.disabled = busy
    target.disabled = busy || target.options.length < 2
    port.disabled = busy || port.options.length < 2
    return ready
  }
  function reset() {
    connected.checked = disconnected.checked = false
    valid()
  }
  async function redetect() {
    if (busy) return
    busy = true
    const previous = port.value
    port.replaceChildren(new Option('检测中…', ''))
    issue.textContent = '正在检测所选的连接…'
    reset()
    try {
      const fresh = await api('instrumentInfo', { target: target.value })
      if (!pane.isConnected || !$('box').open) return
      Object.assign(info, fresh)
      if (info.remote && target.options.length === 1) target.add(new Option('实验电脑 USB · 远程验收', 'remote'))
      setBenchPorts(info, target, port, previous)
      portIssue()
    } catch (e) {
      port.replaceChildren(new Option('未连接', ''))
      issue.textContent = e.message || '检测失败，请重新检测。'
    } finally {
      busy = false
      reset()
    }
  }
  function portIssue() {
    issue.textContent = benchPortIssue(info, target, port)
  }
  target.onchange = () => guard(redetect)
  port.onchange = () => { portIssue(); reset() }
  direction.onchange = segments.onchange = reset
  connected.onchange = disconnected.onchange = valid
  const footer = el('div', '')
  footer.className = 'benchActions'
  footer.append(recover, start)
  const rows = [methodRow, field('连接位置', target), field('USB 端口', port), issue, field('方向', direction)]
  if (method === 'CP') rows.push(field('恒流段数', segments))
  pane.replaceChildren(
    head, ...rows, el('p', we1Bench[method]),
    el('p', '仅用于 WE1 无源网络（100 Ω 串联 1 kΩ ∥ 100 µF），不接真实样品。读数保留仪器原始电位，保存原码和退出记录。'),
    wiring, ...(method === 'HMV' ? [rde] : []), footer,
  )
  setBenchPorts(info, target, port)
  portIssue()
  reset()
}

function showOffsets(box, result) {
  const { readings, passed } = result.offsets
  const bad = readings.filter((row) => !row.passed).length
  const title = el('strong', passed ? '7 项零偏均在限内' : bad + ' 项超限，请现场检查')
  if (bad) title.className = 'outOfRange'
  const table = el('table', '')
  const header = table.createTHead().insertRow()
  const columns = ['通道与灵敏度', '偏差 / mV', '判定']
  const powers = '⁰¹²³⁴⁵⁶'
  for (const name of columns) header.append(el('th', name))
  const data = [columns.join('\t')]
  const body = table.createTBody()
  for (const row of readings) {
    const line = body.insertRow()
    const value = row.offset_V * 1000
    const fields = [row.range == null ? '电位' : '电流 · 10⁻' + powers[row.range] + ' A/V',
      (value > 0 ? '+' : '') + value.toFixed(4), row.passed ? '正常' : '超限']
    if (!row.passed) line.className = 'outOfRange'
    for (const s of fields) line.insertCell().textContent = s
    line.title = '累积原码 ' + row.raw + '，未四舍五入的零偏 ' + value.toPrecision(9) + ' mV'
    data.push([fields[0], value.toPrecision(10), fields[2]].join('\t'))
  }
  if (result.sensitivity) {
    const detail = result.sensitivity
    data.push([], ['目标 / mV', 'DAC 码', '放大后读数 / V', '累积原码'].join('\t'))
    for (const s of detail.samples) data.push([s.target_mV, s.code, s.volts, s.raw].join('\t'))
    data.push(['首档检查', sensitivityStatus(detail)].join('\t'))
    if (detail.result) data.push(['系数', detail.result.factor, '偏差 / %', detail.result.error_pct].join('\t'))
  }
  finishInspection(box, result, title, table, data)
}

function sensitivityStatus(d) {
  return { ok: '首档灵敏度通过', offset: '零偏超限，未施加测试信号',
    deviation: '灵敏度偏差超限', clipped: '输入过载，检查已停止' }[d.state]
}

function explainSensitivity(box, report) {
  box.replaceChildren()
  if (!report) {
    box.textContent = '先检查 7 项零偏，全部通过后施加两个固定的小信号。只核对 1 µA/V 档，要求偏差在 ±10% 内。发现过载立即停止，不自动换点。'
    return
  }
  const d = report.sensitivity
  const status = el('strong', sensitivityStatus(d))
  status.className = d.passed ? 'senseGood' : 'senseReview'
  box.append(status)
  if (d.result && d.state !== 'clipped') {
    const v = d.result.error_pct
    box.append(el('br', ''), '偏差 ' + (v > 0 ? '+' : '') + v.toFixed(4) +
      '%　·　限值 ±10%　·　系数 ' + d.result.factor.toFixed(6))
  }
  if (d.samples.length) {
    box.append(el('br', ''), '放大后读数　' + d.samples.map((s) => s.volts.toFixed(5)).join(' / ') + ' V')
  }
  box.append(el('br', ''), d.passed ? '已发送归零和退出指令。结果仅适用于此档。' : '已发送归零和退出指令。请先核对仪器状态。')
}

function finishInspection(box, result, title, table, data) {
  const top = el('div', '')
  const copy = btn('复制表格', async () => {
    await navigator.clipboard.writeText(data.join('\r\n'))
    copy.textContent = '已复制'
  })
  top.append(title, copy)
  const saved = el('p', '串口已关闭　·　' + (result.path ? '诊断已保存' : '写入失败，请复制表格'))
  if (!result.path) saved.className = 'outOfRange'
  box.replaceChildren(top, table, saved)
  if (result.path) {
    const where = el('details', '')
    where.append(el('summary', '查看文件路径'), el('p', result.path))
    box.append(where)
  }
}


function explainCalibration(description, result) {
  description.replaceChildren()
  if (!result) {
    description.textContent = '核对工作站内保存的系数。不会施加电位或写入仪器。检查结果单独保存在诊断目录。'
    return
  }
  const { comparison: c } = result
  if (c.status === 'polarity') {
    description.append(el('strong', '高速 CC 的两种算法有差异'), el('br', ''),
      '标定时按绝对值计算为 ' + c.creation.toFixed(6) + '，重新加载时原厂改用 1。用标定值作除数，电量绝对值' +
      (c.relative_pct > 0 ? '增大 ' : c.relative_pct < 0 ? '减小 ' : '变化 ') +
      Math.abs(c.relative_pct).toFixed(2) + '%。这是算法差异，实际精度需另测。', el('br', ''),
      '普通积分档不受影响。未自动修正实验数据。')
  } else if (c.status === 'outside') {
    description.textContent = '高速 CC 标定值异常，未套用默认值。请先用已知信号复核。普通积分档不使用这项系数。'
  } else {
    description.textContent = '原厂高速 CC 的标定和重载系数一致。本页仅核对存储数值，测量精度需用已知信号另行验证。'
  }
}

function showCalibration(box, result) {
  const { rows, dac, charge } = result.converters
  const c = result.comparison
  const issues = dac.filter((r) => !r.valid).length + Number(c.status !== 'consistent')
  const title = el('strong', issues ? issues + ' 项需要复核' : '9 项系数均在限内')
  if (issues) title.className = 'outOfRange'
  const table = el('table', '')
  const header = table.createTHead().insertRow()
  const columns = ['通道与档位', '零点 / mV', '系数', '核对']
  const data = [columns.join('\t')]
  for (const name of columns) header.append(el('th', name))
  const body = table.createTBody()
  function row(name, zero, factor, status) {
    const line = body.insertRow()
    if (status) line.className = 'outOfRange'
    line.title = name + '　系数 ' + factor.toPrecision(10)
    for (const v of [name, zero == null ? '—' : zero.toFixed(3), factor.toFixed(6), status || '限内']) {
      line.insertCell().textContent = v
    }
    data.push([name, zero ?? '', factor, status || '限内'].join('\t'))
  }
  for (const r of rows) row('输入 ' + r.channel + ' · ' + r.span + ' V', r.zero * 1000, r.gain)
  for (const r of dac) row('交流 ' + (r.span * 1000).toFixed(2).replace(/\.00$/, '') + ' mV', null, r.factor, r.valid ? '' : '异常')
  row('高速 CC', null, charge.factor, { polarity: '异号', outside: '异常' }[c.status])
  data.push(['高速 CC 标定计算', '', c.creation, '标定时'].join('\t'))
  data.push(['高速 CC 重新加载', '', c.loaded, '原厂采用'].join('\t'))
  if (c.relative_pct != null) data.push(['直接相除的电量差 / %', '', c.relative_pct, '非仪器误差'].join('\t'))
  finishInspection(box, result, title, table, data)
}
