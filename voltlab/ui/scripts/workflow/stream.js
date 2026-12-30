'use strict'

// The readout follows the latest committed measurements, not the cursor or
// selected/processed graph. All charge quantities use C and potentials use V.
function liveMeasurementText(readout) {
  if (!readout) return { text: '', detail: '' }
  const values = [],
    details = []
  const fmt = (n) => Number(n.toPrecision(5)).toString()
  const seconds = (s) =>
    s >= 3600
      ? Math.floor(s / 3600) + ' h ' + Math.floor((s % 3600) / 60) + ' min ' + (s % 60).toFixed(1) + ' s'
      : s >= 60
        ? Math.floor(s / 60) + ' min ' + (s % 60).toFixed(1) + ' s'
        : fmt(s) + ' s'
  if (readout.phase) values.push(readout.phase)
  if (readout.elapsed) {
    const { value, source } = readout.elapsed
    if (Number.isFinite(value)) {
      const label = source.startsWith('主机')
        ? 't接收'
        : source.startsWith('按记录')
          ? 't估算'
          : 't已记录'
      values.push(label + ' ' + seconds(value))
      details.push(source + '：' + seconds(value))
    }
  }
  if (readout.current && Number.isFinite(readout.current.value)) {
    const { value, source, sign, overload } = readout.current
    const magnitude = Math.abs(value)
    const [scale, unit] =
      magnitude >= 1 || !magnitude
        ? [1, 'A']
        : magnitude >= 1e-3
          ? [1e3, 'mA']
          : magnitude >= 1e-6
            ? [1e6, 'µA']
            : magnitude >= 1e-9
              ? [1e9, 'nA']
              : [1e12, 'pA']
    const current = fmt(value * scale) + ' ' + unit
    values.push('I原始 ' + current + (overload ? '（溢出）' : ''))
    details.push(source + '：' + current + '（' + sign + '）')
  }
  if (readout.potential && Number.isFinite(readout.potential.value)) {
    const { value, source, setpoint } = readout.potential
    values.push((setpoint ? 'E设定 ' : 'E原始 ') + fmt(value) + ' V')
    details.push(source + '：' + fmt(value) + ' V')
  }
  if (readout.charge && Number.isFinite(readout.charge.value)) {
    const { value, kind, source, caution } = readout.charge
    const label =
      {
        receiver: 'Q接收累计',
        native_model: 'Q原厂算法复算',
        integral: 'Q首末积分',
        recorded: 'Q记录',
      }[kind] || 'Q记录'
    values.push(label + ' ' + fmt(value) + ' C')
    details.push(source + '：' + fmt(value) + ' C')
    if (caution) details.push(caution)
  }
  if (Number.isFinite(readout.frequency)) values.push('f ' + fmt(readout.frequency) + ' Hz')
  return { text: values.join(' · '), detail: details.join('；') }
}

// The terminal status uses the same persisted evidence as history, not just
// the session lifecycle or the currently selected analysis channel.
function terminalMeasurementText(info) {
  if (!info?.recordSummary)
    return {
      text: info?.state === 'complete' ? '流程已结束 · 完整性待核对' : '保留片段 · 完整性待核对',
      detail: info?.recordSummaryIssue || '暂无记录完整性证据',
      review: info?.state === 'complete',
    }
  const row = info.recordSummary
  const text = [recordBrowser.badgeText(row), recordBrowser.pointCount(row), recordBrowser.warning(row)]
    .filter(Boolean)
    .join(' · ')
  return {
    text,
    detail: recordBrowser.deviceQuality(row),
    review: recordBrowser.statusOf(row) === '待核对',
  }
}

// Channel previews exist only while reading. Python publishes the complete library
// once the last transaction finishes, including any unselected channels.
const signalInput = (() => {
  let active = null

  const staged = ['ca', 'cc', 'step', 'ssf']

  const phased = ['cp', 'psa']
  const timedMethods = { it: '恒电位试读', be: '电解与电量', ocp: '开路电位', ecn: '噪声与统计' }
  const impedanceMethods = { eis: '扫频与相位', impe: '偏置与阻抗', impt: '时间与阻抗' }
  const pulseMethods = { dpa: '两路与差值', ddpa: '双差分四路', tpa: '第三脉冲', ipad: '积分窗与电量' }
  const scanMethods = {
    cv: '循环与寻峰',
    lsv: '扫描与寻峰',
    scv: '阶梯与寻峰',
    tafel: '去程与回程',
    dpv: '脉冲差值',
    npv: '末端采样',
    dnpv: '双脉冲差值',
    swv: '正向、反向与差值',
    acv: '基频与分量',
    shacv: '二次谐波与分量',
  }
  const trialKey = () => {
    if (tech in impedanceMethods) return 'impedance'
    if (tech in pulseMethods) return 'pulses'
    if (tech in scanMethods) return 'sweeps'
    if (tech in timedMethods) return 'timed'
    if (phased.includes(tech)) return 'phases'
    if (staged.includes(tech)) return 'stages'
    return { istep: 'drive', cpcr: 'drive', ftacv: 'modulation', hmv: 'modulation' }[tech]
  }

  function sourceMenu() {
    const source = select([['file', '打开 VLRX 文件…']])
    if (tech in impedanceMethods)
      source.add(new Option(code(tech) + ' · 本次设定　' + impedanceMethods[tech], 'impedance'))
    if (tech in pulseMethods)
      source.add(new Option(code(tech) + ' · 本次设定　' + pulseMethods[tech], 'pulses'))
    if (tech in scanMethods)
      source.add(new Option(code(tech) + ' · 本次设定　' + scanMethods[tech], 'sweeps'))
    if (tech in timedMethods)
      source.add(new Option(code(tech) + ' · 本次设定　' + timedMethods[tech], 'timed'))
    if (staged.includes(tech)) {
      source.add(new Option(code(tech) + ' · 本次设定　分段试读', 'stages'))
    }
    if (phased.includes(tech)) {
      source.add(new Option(code(tech) + ' · 本次设定　分时试读', 'phases'))
    }
    if (['istep', 'cpcr'].includes(tech)) {
      const name = code(tech) + ' · 本次设定'
      source.add(new Option(name + '　完整接收', 'drive'))
      source.add(new Option(name + '　模拟越限', 'driveLimit'))
    }
    if (['ftacv', 'hmv'].includes(tech)) {
      source.add(
        new Option(
          code(tech) + ' · 本次设定　' + (tech === 'hmv' ? '转速调制' : '已知谐波'),
          'modulation',
        ),
      )
    }
    for (const [group, rows] of Object.entries(groups)) {
      const section = document.createElement('optgroup')
      section.label = group
      for (const [id, label] of rows) {
        const key = code(id)
        section.append(new Option(key + '　' + label, 'method/' + key))
      }
      source.append(section)
    }
    source.add(new Option('中途断开　i-t 仅收到 750 个完整点', 'truncated'))
    return source
  }
  const descriptions = {
    impedance: '用已知电路生成电流和电压采样窗，逐点检查阻抗、相位与保存结果。试读不连接仪器。',
    modulation: '按本次设定生成模拟电流，核对采样顺序与分析结果。不会启动工作站或旋转电极。',
    drive: '使用本次设定的电流、时序和电位限值。合成电位只用于测试，不能预测样品响应。',
    driveLimit:
      '在约三分之二处插入一个越限读数，检查曲线是否在前一个有效点结束。越限详情单独保存。此处不测试硬件停机。',
    SWV: '可分别查看正向、反向电流或差值。所有通道会同步保存。',
    'i-t': '第 351 点带有溢出标志，可在原始数据表中检查。',
    truncated: '合成信号在第 751 点中断。程序只保留此前完整的采样点。',
    IMP: '阻抗谱采用 12 Ω 串联 180 Ω 与 80 µF 的并联支路。',
    IMPT: '20 Hz 下观察并联电阻随时间减小的过程。',
    IMPE: '20 Hz 下观察并联电阻随电位变化的过程。',
    CV: '1 kΩ 电阻往返扫描。电流按原始电位计算，切换 RHE 时只平移电位轴。',
    LSV: '1 kΩ 电阻单向扫描。每变化 0.1 V，电流变化约 0.1 mA。',
    OCPT: '观察电位逐渐稳定的过程。图上换算到 RHE，原始记录保留参比电位。',
    SSF: '本例只演示一个扫描段。',
    ECN: '选择一路绘图，电流和电压同步保存。右侧同时计算两路噪声统计。',
    file: '跟随写入时，程序等到当前块完整并通过校验后才更新曲线。可随时手动结束。',
  }

  function open(method) {
    if (watching) throw Error('请先停止目录监测')
    if (playing) throw Error('请先结束当前记录')
    const pane = el('div', '')
    pane.id = 'inputPane'
    const source = sourceMenu()
    const summary = el('div', '')
    summary.className = 'streamSummary'
    const name = el('strong', '')
    const meta = el('span', '')
    summary.append(name, meta)
    const choose = btn('另选文件…', () => inspect('file'))
    const channel = el('select', '')
    const speed = select([
      ['6', '约 6 秒'],
      ['15', '约 15 秒'],
      ['30', '约 30 秒'],
      ['0', '尽快读完'],
      ['follow', '跟随文件写入'],
    ])
    speed.value = '15'
    const idle = select([
      ['0', '等到手动结束'],
      ['5', '5 秒无完整新点'],
      ['30', '30 秒无完整新点'],
      ['120', '2 分钟无完整新点'],
      ['600', '10 分钟无完整新点'],
      ['3600', '1 小时无完整新点'],
    ])
    const deadline = field('停止跟随', 'inputIdle', idle)
    deadline.hidden = true
    speed.onchange = () => {
      deadline.hidden = speed.value !== 'follow'
    }
    const mode = select([
      ['raw', '曲线与极值'],
      ['autopeak', '自动寻峰'],
      ['chargeTime', '累积电量'],
      ['currentRatio', '电流比'],
    ])
    const note = el('p', '')
    const reference = el('p', '')
    reference.className = 'streamReference'
    const start = btn('开始离线接收', begin)
    start.className = 'primary'
    start.id = 'inputBegin'
    let input = null
    let previous = ''
    function field(title, id, element) {
      element.id = id
      const row = line(title, element)
      row.firstChild.htmlFor = id
      return row
    }
    function update() {
      if (!input) return
      const auto = channel.value === '-1'
      const row = input.channels[Math.max(0, +channel.value)]
      mode.options[1].disabled = !row.peaks
      const timed = row.kind === 't' && ['i-t', 'CA', 'BE', 'STEP'].includes(input.method)
      mode.options[2].hidden = mode.options[2].disabled = !timed
      mode.options[3].hidden = mode.options[3].disabled = !timed || !['i-t', 'BE'].includes(input.method)
      const peakTrial = previous === 'sweeps' && !['tafel', 'npv'].includes(tech) && input.planned >= 16
      const rawTrial =
        input.phaseNote || input.stageNote || (input.trialNote && !peakTrial) || input.method === 'ECN'
      mode.value = rawTrial
        ? 'raw'
        : timed && input.method === 'BE'
          ? 'chargeTime'
          : row.peaks
            ? 'autopeak'
            : 'raw'
      mode.options[0].textContent = input.phaseNote
        ? '曲线与阶段统计'
        : input.stageNote
          ? '曲线与分段响应'
          : input.method === 'ECN'
            ? '曲线与噪声统计'
            : '曲线与极值'
      while (mode.options.length > 4) mode.remove(4)
      if (row.kind === 'Z') {
        mode.options[0].textContent = 'Nyquist · 复平面'
        mode.add(new Option('Bode · 幅值', 'bode'))
        mode.add(new Option('Bode · 相位', 'phase'))
        mode.add(new Option('Bode · 负相位', 'negative'))
      }
      if (row.net) mode.add(new Option('原电量与净电量', 'netCharge'))
      if (row.pulseMode) {
        mode.add(
          new Option(row.pulseMode === 'pulsePairs' ? '两组差值' : '采样窗与整周期电量', row.pulseMode),
        )
        if (previous === 'pulses') mode.value = row.pulseMode
      }
      if (row.fourier) {
        mode.add(new Option('全部谐波峰值', 'ft/all'))
        if (row.fourier.points >= 16) mode.add(new Option('漂移与谐波联合拟合', 'ft/joint'))
        for (let k = 1; k <= row.fourier.bands; k++) {
          const hz = +(row.fourier.hz * k).toPrecision(6)
          mode.add(new Option(k + 'f · ' + hz + ' Hz 峰值', 'ft/h' + k))
        }
        for (const [id, label] of [
          ['dc', '直流均值'],
          ['rms', '交流有效值'],
          ['spectrum', '单边频谱'],
        ])
          mode.add(new Option(label, 'ft/' + id))
        mode.value = row.fourier.bands > 1 ? 'ft/all' : 'ft/h1'
      }
      mode.disabled = auto || (!row.peaks && !timed && !row.fourier && !row.pulseMode && row.kind !== 'Z')
      const kind = $('kind')
      const electrode = kind.selectedOptions[0]?.textContent
      const needed =
        kind.value === 'total'
          ? ['offset']
          : kind.value === 'she'
            ? ['ph', 'temp', 'offset']
            : ['ph', 'temp']
      const complete = kind.value && needed.every((id) => $(id).value.trim() !== '')
      const original = $('options').elements.basis.value === 'original'
      reference.hidden = !input.phaseNote && !input.stageNote && !['E', 'V', 'ZE'].includes(row.kind)
      reference.textContent = original
        ? '按原始电位显示，不换算 RHE'
        : !complete
          ? '参比条件未齐，按原始电位显示'
          : kind.value === 'total'
            ? '按主界面总偏移 ' + $('offset').value + ' V 换算至 RHE'
            : [electrode, 'pH ' + $('ph').value, $('temp').value + ' °C', '换算至 RHE'].join('　')
    }
    function busy(on) {
      source.disabled = choose.disabled = on
      start.disabled = on || !input
    }
    async function inspect(key) {
      busy(true)
      text('feedback', '')
      try {
        const custom = key === trialKey() || key === 'driveLimit'
        const descriptor = await api('captureInspect', { source: key, ...(custom ? { row: row() } : {}) })
        if (!descriptor) return
        input = descriptor
        previous = key
        name.textContent = input.title
        meta.textContent = [
          input.origin === 'synthetic' ? '合成自检' : '外部字节 · 未验证',
          input.planned.toLocaleString() + ' 点',
          input.channels.length + ' 路全部保存',
        ].join('　')
        choose.hidden = !input.file
        const explanation = input.phaseNote || input.stageNote || input.trialNote
        note.textContent = explanation
          ? explanation + ' 仅用于检查时序和分析，不预测样品响应。'
          : custom
            ? descriptions[key]
            : input.file
              ? descriptions.file
              : [
                  descriptions[key === 'truncated' ? key : input.method],
                  '示例使用固定采样参数，不预测当前实验的结果。',
                ]
                  .filter(Boolean)
                  .join(' ')
        channel.replaceChildren()
        if (input.phaseNote && input.channels.length > 1) channel.add(new Option('跟随阶段自动切换', -1))
        input.channels.forEach(({ label, kind }, i) => {
          const count = input.lengths?.[i]
          const title = [label, types[kind] || kind, count && count.toLocaleString() + ' 点']
            .filter(Boolean)
            .join(' · ')
          const option = new Option(title, i)
          option.disabled = count < 2
          channel.add(option)
        })
        channel.disabled = channel.length === 1
        speed.options[4].disabled = !input.file
        if (speed.value === 'follow' && !input.file) speed.value = '15'
        speed.onchange()
        update()
      } finally {
        source.value = previous
        busy(false)
      }
    }
    async function begin() {
      if (!input || active) return
      busy(true)
      const last = { files, view, ...payload() }
      try {
        const follow = speed.value === 'follow'
        const options = {
          ...Object.fromEntries(new FormData($('options'))),
          ref: ref(),
          area: $('area').value,
          paper: paper(),
        }
        const reply = await api('captureStart', {
          token: input.token,
          channel: Math.max(0, +channel.value),
          followPhase: channel.value === '-1',
          ...(mode.value === 'ft/joint'
            ? { mode: 'fourier', ftView: 'all', ftMethod: 'joint' }
            : mode.value.startsWith('ft/')
              ? { mode: 'fourier', ftView: mode.value.slice(3) }
              : { mode: mode.value }),
          follow,
          idle: follow ? +idle.value : 0,
          seconds: follow ? 0 : +speed.value,
          options,
        })
        await present(reply, last)
      } finally {
        busy(false)
      }
    }
    source.onchange = () => guard(() => inspect(source.value))
    channel.onchange = update
    const actions = el('div', '')
    actions.className = 'streamActions'
    actions.append(el('span', '只读测试数据，不连接仪器'), start)
    pane.append(
      field('输入来源', 'inputSource', source),
      summary,
      choose,
      field('显示通道', 'inputChannel', channel),
      field('同步分析', 'inputMode', mode),
      field('读取速度', 'inputSpeed', speed),
      deadline,
      reference,
      note,
      actions,
    )
    dialog('离线分块接收', [pane])
    // The Tools menu is independent of any unfinished editor fields.
    const fromDesign = typeof method === 'string' && method === code(tech)
    const key = typeof method === 'string' && method ? method : code(tech)
    return inspect((fromDesign && trialKey()) || 'method/' + key)
  }

  function liveChannels(reply) {
    const menu = $('liveChannel')
    const choices = reply.channels || []
    menu.hidden = choices.length < 2
    menu.disabled = true
    menu.replaceChildren(...choices.map(({ index, label }) => new Option(label, index)))
    const context = reply.options.capture
    if ((context.phased || context.origin === 'we1-live') && choices.length > 1)
      menu.add(new Option('跟随阶段', -1), 0)
    const run = active
    run.menu = context.followPhase ? -1 : context.channel
    menu.value = String(run.menu)
    menu.onchange = () =>
      guard(async () => {
        if (!active || active !== run || menu.disabled) return
        menu.disabled = true
        $('snapshot').disabled = true
        run.pending = true
        try {
          const next = +menu.value
          const seq = await api('channelLive', { record: run.record, channel: next })
          if (active !== run) return
          run.until = seq
          if (run.applied !== next) status('正在切换显示通道 · 全部通道继续记录')
        } catch (error) {
          if (active === run) {
            menu.value = String(run.menu)
            run.until = 0
            issue(error)
          }
        } finally {
          run.pending = false
        }
      })
    run.applied = reply.options.capture.channel
  }

  function syncChannel(info) {
    if (!active || !info.capture) return
    const selected = info.capture.channel
    const menu = $('liveChannel')
    if (active.applied !== selected) {
      active.applied = selected
      for (const box of $('files').querySelectorAll('input[type="checkbox"]')) {
        box.checked = +box.value === active.offset + selected
      }
      if (info.capture.phased || info.capture.independent || info.capture.method === 'ECN') {
        plotNav.restore()
        updateSelection()
      }
      $('files').children[active.offset + selected]?.scrollIntoView({ block: 'nearest' })
      const label = [...menu.options].find((item) => +item.value === selected)?.textContent
      status('正在显示 ' + label + ' · 全部通道继续记录')
    }
    if (info.revision >= active.until) active.until = 0
    if (!active.pending && !active.until) {
      active.menu = info.capture.followPhase ? -1 : (info.capture.requested ?? selected)
      menu.value = String(active.menu)
    }
    if (info.capture.phased || info.capture.independent) {
      const s = info.capture
      if (s.counts[selected] >= 2 && !axes?.stages?.phased) {
        text(
          'shift',
          s.shift === ''
            ? '原始电位 · 不换算 RHE'
            : s.shift == null
              ? '电流通道'
              : 'RHE = E参比 ' + signed(+s.shift) + ' V',
        )
      }
      for (const option of menu.options) {
        option.disabled = +option.value >= 0 && info.capture.counts[+option.value] < 2
      }
    }
    menu.disabled =
      !!active.pending || !!active.until || info.points < 2 || paused || livePending || !!liveIssue
  }

  async function present(reply, last, device = false) {
    active = {
      last,
      offset: reply.offset,
      device,
      record: reply.record,
      noise: device && reply.options.capture?.method === 'ECN',
      we1: reply.options.capture?.origin === 'we1-live',
      internal: reply.options.capture?.origin === 'internal',
    }
    $('box').close()
    try {
      presentRecord(reply.files, reply.ids, reply.options)
      liveChannels(reply)
      startPlayback(reply.record)
      text(
        'shift',
        active.internal
          ? '内置电阻 · 不换算 RHE'
          : reply.options.basis === 'original'
            ? '原始电位 · 不换算 RHE'
            : !reply.options.shift
              ? '当前数据不换算电位'
              : 'RHE = E参比 ' + signed(+reply.options.shift) + ' V',
      )
      $('files').children[reply.ids[0]]?.scrollIntoView({ block: 'nearest' })
    } catch (e) {
      const stopped = await api('end')
      finish(stopped)
      throw e
    }
  }

  function phaseSummary(s) {
    return s.counts.map((n, i) => s.labels[i] + ' ' + n.toLocaleString()).join(' / ')
  }

  function progress(info) {
    const s = info.capture
    const count = info.points.toLocaleString()
    const measurement = liveMeasurementText(info.readout)
    const action = active.device
      ? s.waiting ||
        (active.we1
          ? 'WE1 台架采集'
          : active.internal
            ? '内置电阻'
            : active.noise
              ? '断夹电流'
              : 'USB 空载采集')
      : paused
        ? '读取暂停'
        : s.waiting
          ? '等待写入'
          : '离线接收'
    const separate = s.phased || s.independent
    const waiting = separate && !s.followPhase && s.channel !== s.requested
    text(
      'source',
      action + ' · ' + s.method + ' · ' + (waiting ? '等候' + s.labels[s.requested] : count + ' 点'),
    )
    text(
      'live',
      [
        measurement.text,
        '已存 ' +
          count +
          (Number.isSafeInteger(info.total) ? ' / ' + info.total.toLocaleString() : '') +
          ' 点',
        separate ? phaseSummary(s) : s.channels + ' 路',
        s.waiting && s.pendingBytes ? '下个点 ' + s.pendingBytes + '/' + s.sampleBytes + ' 字节' : '',
        s.waiting && s.remaining != null && !paused ? '等待上限还剩 ' + s.remaining + ' 秒' : '',
        s.overflows ? '溢出 ' + s.overflows + ' 点' : '',
        info.saved ? info.saved + ' 次已保存分析标记' : '',
        info.draft ? '分析草稿未保存' : '',
        info.savePending ? '标记正在落盘' : '',
      ]
        .filter(Boolean)
        .join(' · '),
    )
    $('live').title = [
      measurement.detail,
      info.readoutIssue,
      s.waiting || (active.device ? '原始读数与到达时间逐点保存' : '已校验 ' + s.blocks + ' 个输入块'),
    ]
      .filter(Boolean)
      .join('；')
    $('snapshot').disabled =
      info.points < 2 || livePending || !!liveIssue || !!active.pending || !!active.until
    for (let i = active.offset; i < files.length; ++i) {
      files[i][2] = s.counts?.[i - active.offset] ?? info.points
      const line = $('files').children[i].querySelector('small')
      line.textContent = channelLine(files[i])
    }
  }

  function finish(info) {
    if (!active) return
    const { last, offset, device, internal, noise, we1 } = active
    active = null
    $('liveChannel').hidden = true
    $('liveChannel').replaceChildren()
    $('liveChannel').onchange = null
    freeze(false)
    const library = info?.library
    const data = library?.ids.length
    if (data) {
      presentRecord(library.files, library.ids, library.options)
      $('files').children[library.ids[0]]?.scrollIntoView({ block: 'nearest' })
    } else {
      for (let i = offset; i < files.length; ++i) recipes.delete(String(i))
      presentRecord(last.files, last.ids, last.o)
      if (last.view !== 'curve') switchView(last.view)
    }
    const fallback = info?.raw && info?.waiting ? '保留原始曲线。' + info.waiting : ''
    const problem = info?.error || info?.capture?.issue || fallback
    const count = info?.points?.toLocaleString() || '0'
    const single = device && !data && info?.points === 1 && !info?.error
    const we1Saved = we1 && info?.savedFile
    const terminal = terminalMeasurementText(info)
    const summary = data
      ? terminal.text
      : single
        ? '已保存单个读数'
        : we1Saved
          ? '已保存检查记录'
          : '未生成记录'
    const overflow = info?.capture?.overflows
    const warning = overflow ? ' · 溢出 ' + overflow + ' 点' : ''
    const receipt = info?.capture
    const stopped = device && Number.isInteger(receipt?.stopAt) && Number.isInteger(receipt?.afterStop)
    const detail =
      stopped && info.points
        ? '请求停止时已收 ' +
          receipt.stopAt.toLocaleString() +
          ' 点，收尾补收 ' +
          receipt.afterStop.toLocaleString() +
          ' 点，共保存 ' +
          count +
          ' 点' +
          (receipt.remainder ? '。' + receipt.remainder : '')
        : ''
    text(
      'live',
      info?.error
        ? we1Saved
          ? '采集需核对 · 已保留检查记录'
          : '记录异常 · 请核对状态'
        : summary + warning,
    )
    if (we1Saved || ((data || single) && !info.error)) appendRecordCopy(info.record)
    const label = we1 ? 'WE1 台架检查' : internal ? '内置电阻检查' : noise ? '断夹电流检查' : '空载检查'
    $('live').title = [
      problem,
      data ? terminal.text : '',
      terminal.detail,
      device ? label + '已写入历史记录' : '离线接收记录已保存到历史',
    ]
      .filter(Boolean)
      .join('；')
    const saved = info?.draft
      ? '原始数据已保存 · 当前分析为未归档草稿，可手动保存分析'
      : device
        ? label + '已结束 · 可在历史记录中查看原码和到达时间'
        : '各通道已保存，可在历史记录中查看显式保存的标记'
    const empty = single
      ? '单点读数已保存到历史，未形成曲线'
      : we1Saved
        ? '检查记录已保存到历史，未形成曲线'
        : '接收已结束，未形成曲线'
    status(
      problem || detail || (data && terminal.review ? terminal.text : data ? saved : empty),
      !!problem || (data && terminal.review),
    )
    if (device && problem && !info?.points && info?.capture?.diagnostic) {
      const d = info.capture.diagnostic
      const headline = el('p', problem)
      headline.id = 'benchFailure'
      headline.setAttribute('role', 'alert')
      const result = el('p', d.方法 + '　·　' + d.位置 + '　·　未收到完整点')
      const controls = el('p', '退出指令' + d.退出指令 + '　·　端口关闭' + d.端口关闭)
      const file = el(
        'small',
        d.诊断文件 ? '诊断文件　' + d.诊断文件 : '诊断文件未写入，请保留本窗口信息。',
      )
      file.style.overflowWrap = 'anywhere'
      file.style.userSelect = 'text'
      const checks = []
      const c = d.启动检查
      if (c?.kind === 'internal-1k') {
        const details = [d.失败环节]
        if (Number.isFinite(c.resistance_ohm))
          details.push('内阻估算 ' + c.resistance_ohm.toFixed(1) + ' Ω')
        if (Number.isFinite(c.zero_current_uA))
          details.push('采集档零点 ' + c.zero_current_uA.toFixed(3) + ' µA')
        checks.push(el('p', details.join('　·　')))
      }
      if (c?.kind === 'ecn-current' && Number.isFinite(c.largest_mV)) {
        checks.push(el('p', '七项零偏中的最大绝对值 ' + c.largest_mV.toFixed(3) + ' mV'))
      }
      dialog('工作站检查中断', [result, headline, ...checks, controls, file])
    }
  }

  return {
    open,
    present,
    get we1() {
      return !!active?.we1
    },
    get noise() {
      return !!active?.noise
    },
    get internal() {
      return !!active?.internal
    },
    get record() {
      return active?.record
    },
    get device() {
      return !!active?.device
    },
    progress,
    syncChannel,
    finish,
    get active() {
      return !!active
    },
  }
})()
