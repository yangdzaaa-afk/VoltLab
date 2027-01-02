'use strict'

// Keep the original strings and scientific/state values unchanged.
const streamLabel = (zh, en) => typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)

// Generated acquisition evidence only. Unknown strings (including arbitrary
// record metadata) are displayed verbatim, never guessed or used as state.
const streamEvidence = new Map([
  ['原始采样时间坐标', 'Raw sample-time coordinates'],
  ['主机收到时间，不等于仪器采样时刻', 'Host receive time, not instrument sample time'],
  ['按记录采样间隔计算，不含静置或传输延时', 'Estimated from recorded sample interval; excludes settling and transfer delay'],
  ['累计采样时间', 'Accumulated sampling time'],
  ['仪器采样时间', 'Instrument sampling time'],
  ['保持设定电位，未换算 RHE', 'Hold setpoint vs. reference'],
  ['保持段电流', 'Hold current'],
  ['恒流段电位', 'Potential under current control'],
  ['原始电流，未按面积归一或应用分析变换', 'Raw current; no area normalization or analysis transformation'],
  ['按记录方向', 'Recorded current direction'],
  ['氧化为正', 'Oxidation positive'],
  ['还原为正', 'Reduction positive'],
  ['采集负号 · FTACV', 'Acquired negative sign · FTACV'],
  ['锁相电流幅值，未按面积归一', 'Lock-in magnitude before area normalization'],
  ['幅值无正负方向', 'Unsigned magnitude'],
  ['原始扫描设定电位，未换算 RHE', 'Raw scan setpoint potential; no RHE conversion'],
  ['原始电位，未换算 RHE', 'Raw potential; no RHE conversion'],
  ['沉积监测电量按原厂主机算法复算（均值×上一次时刻），不是固件独立累计值', 'Deposition-monitor charge reconstructed using vendor host algorithm (mean × previous time); not independent firmware accumulation'],
  ['积分窗平均电流，未按面积归一', 'Mean current within the integration window, before area normalization'],
  ['仅累计各积分窗内的电量，未外推到整周期', 'Charge summed over the integration windows only'],
  ['原始记录电量', 'Raw recorded charge'],
  ['接收端按原始电流与采样间隔逐点累计，不是固件独立库仑计数', 'Receiver accumulation from raw current and sampling interval; not independent firmware coulomb count'],
  ['原始记录表中的电量列，来源由该记录决定', 'Charge column from original record; provenance defined by that record'],
  ['按已提交原始计时电流在首末采样点之间作梯形积分，未外推到零时刻', 'Trapezoidal integration of committed raw current between first and last sample; not extrapolated to zero time'],
  ['已记录数据含溢出点，累计电量可能受影响', 'Recorded data contain overflow points; accumulated charge may be affected'],
  ['无法读取', 'Unreadable'],
  ['待核对', 'Review required'],
  ['已保存', 'Saved'],
  ['退出待核对', 'Device exit requires review'],
  ['阶段快照', 'Stage snapshot'],
  ['分析已保存', 'Analysis saved'],
  ['监测记录已保存', 'Monitoring record saved'],
  ['流程已结束', 'Process ended'],
  ['手动停止', 'Manually stopped'],
  ['异常中断', 'Unexpected interruption'],
  ['记录已停止', 'Record stopped'],
  ['未完成', 'Incomplete'],
  ['采集阶段快照，不代表仪器已停止', 'Acquisition snapshot; does not establish that the instrument stopped'],
  ['退出指令已发送', 'Exit command sent'],
  ['退出未确认', 'Exit not confirmed'],
  ['端口已关闭', 'Port closed'],
  ['端口关闭未确认', 'Port closure not confirmed'],
  ['未记录退出指令', 'Exit command not recorded'],
  ['未记录端口关闭', 'Port closure not recorded'],
  ['记录块或清单不一致', 'Record block or manifest inconsistent'],
  ['点数与元数据不一致', 'Point count inconsistent with metadata'],
  ['存储范围达到计划（待回读）', 'Stored extent matches the plan (read-back pending)'],
  ['点数符合计划', 'Point count matches the plan'],
  ['点数不足计划', 'Fewer points than planned'],
  ['点数超出计划', 'More points than planned'],
  ['各路点数与计划不符', 'Channel point counts differ from plan'],
  ['变长记录', 'Variable-length record'],
  ['无固定计划点数', 'No fixed planned point count'],
  ['部分计划点数未记录或无法核对', 'Some planned point counts are unrecorded or cannot be verified'],
  ['计划点数未记录', 'Planned point count not recorded'],
  ['临时恢复', 'Temporary recovery'],
])
const streamKnown = value => streamEvidence.has(value) ? streamLabel(value, streamEvidence.get(value)) : value
const streamEvidenceText = value => value ? value.split(' · ').map(streamKnown).join(' · ') : value
const streamNotice = value => typeof runtimeNotice === 'function' ? runtimeNotice(value) : value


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
  if (readout.phase) values.push(streamKnown(readout.phase))
  if (readout.elapsed) {
    const { value, source } = readout.elapsed
    if (Number.isFinite(value)) {
      const label = source.startsWith('主机')
        ? streamLabel('t接收', "t received")
        : source.startsWith('按记录')
          ? streamLabel('t估算', "t estimated")
          : streamLabel('t已记录', "t recorded")
      values.push(label + ' ' + seconds(value))
      details.push(streamKnown(source) + '：' + seconds(value))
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
    const currentLabel = readout.current.windowMean ? streamLabel('I窗均 ', 'I window mean ') : readout.current.magnitude ? streamLabel('I幅值 ', 'I magnitude ') : readout.current.sampleNumber ? 'I' + readout.current.sampleNumber + ' ' : readout.current.difference ? streamLabel('ΔI差值 ', 'ΔI difference ') : streamLabel('I原始 ', "I raw ")
    values.push(currentLabel + current + (overload ? streamLabel('（溢出）', " (overflow)") : ''))
    details.push(streamKnown(source) + '：' + current + '（' + streamKnown(sign) + '）')
  }
  if (Number.isFinite(readout.controlCurrent?.value)) {
    const current = streamLabel('控制电流监视 ', 'Current monitor ') + fmt(readout.controlCurrent.value * 1e3) + ' mA'
    values.push(current)
    details.push(current + streamLabel(' · 原厂标度，未计入电量', ' · Native scale, excluded from charge'))
  }
  if (Number.isFinite(readout.auxiliaryVoltage?.value)) {
    const voltage = streamLabel('辅助电压 ', 'Aux voltage ') + fmt(readout.auxiliaryVoltage.value) + ' V'
    values.push(voltage)
    details.push(voltage + streamLabel(' · 无参比偏移', ' · No reference shift'))
  }
  if (Number.isFinite(readout.noiseVoltage?.value)) {
    const label = streamLabel('电压噪声 ', 'Voltage noise ')
    const voltage = fmt(readout.noiseVoltage.value * 1e6) + ' µV'
    values.push(label + voltage)
    details.push(label + voltage + streamLabel(' · 无参比偏移', ' · No reference shift'))
  }
  if (readout.potential && Number.isFinite(readout.potential.value)) {
    const { value, source, setpoint, rhe, alert, alertCount } = readout.potential
    if (Number.isFinite(rhe)) values.push('E ' + fmt(rhe) + ' V vs. RHE')
    if (alert === 1) values.push(streamLabel('超出开路提醒上限', 'OCP above alert limit'))
    if (alert === -1) values.push(streamLabel('低于开路提醒下限', 'OCP below alert limit'))
    if (alertCount > 0) details.push(streamLabel('累计提醒点数 ', 'Points outside OCP limits ') + alertCount)
    values.push((setpoint ? streamLabel('E设定 ', "E setpoint ") : streamLabel('E原始 ', "E raw ")) + fmt(value) + ' V')
    details.push(streamKnown(source) + '：' + fmt(value) + ' V')
  }
  if (readout.charge && Number.isFinite(readout.charge.value)) {
    const { value, kind, source, caution } = readout.charge
    const label =
      {
        receiver: streamLabel('Q接收累计', "Q receiver cumulative"),
        native_model: streamLabel('Q原厂算法复算', "Q vendor-model reconstruction"),
        window_sum: streamLabel('Q窗内累计', 'Q sampled windows'),
        integral: streamLabel('Q首末积分', "Q first-to-last integral"),
        recorded: streamLabel('Q记录', "Q recorded"),
      }[kind] || streamLabel('Q记录', "Q recorded")
    const { intervalIntegral, cutoffActive } = readout.charge
    if (kind === 'receiver' && Number.isFinite(intervalIntegral)) {
      const q = streamLabel('Q按设定间隔积分 ', "Q interval sum ") + fmt(intervalIntegral) + ' C'
      const native = (cutoffActive ? streamLabel('Q截止累计 ', "Q cutoff sum ") : streamLabel('Q原厂累计 ', "Q vendor sum ")) + fmt(value) + ' C'
      values.push(q)
      if (cutoffActive) values.push(native)
      details.push(q + streamLabel('（含首个采样周期，双精度）', " (includes the first interval, double precision)"))
      details.push(native + streamLabel('（逐点单精度）', " (single precision per sample)"))
    } else {
      values.push(label + ' ' + fmt(value) + ' C')
    }
    details.push(streamKnown(source) + '：' + fmt(value) + ' C')
    if (caution) details.push(streamKnown(caution))
  }
  if (Number.isFinite(readout.frequency)) values.push('f ' + fmt(readout.frequency) + ' Hz')
  return { text: values.join(' · '), detail: details.join('；') }
}

// The terminal status uses the same persisted evidence as history, not just
// the session lifecycle or the currently selected analysis channel.
function terminalMeasurementText(info) {
  if (!info?.recordSummary)
    return {
      text: info?.state === 'complete' ? streamLabel('流程已结束 · 完整性待核对', "Process ended · Integrity requires review") : streamLabel('保留片段 · 完整性待核对', "Retained partial record · Integrity requires review"),
      detail: streamNotice(info?.recordSummaryIssue) || streamLabel('暂无记录完整性证据', "No record-integrity evidence yet"),
      review: info?.state === 'complete',
    }
  const row = info.recordSummary
  const text = [
    streamEvidenceText(recordBrowser.badgeText(row)),
    recordBrowser.pointCount(row, true),
    streamEvidenceText(recordBrowser.warning(row)),
  ]
    .filter(Boolean)
    .join(' · ')
  return {
    text,
    detail: streamEvidenceText(recordBrowser.deviceQuality(row)),
    review: recordBrowser.statusOf(row) === '待核对',
  }
}

// Channel previews exist only while reading. Python publishes the complete library
// once the last transaction finishes, including any unselected channels.
const signalInput = (() => {
  let active = null
  let lastProgress = null

  const staged = ['ca', 'cc', 'step', 'ssf']

  const phased = ['cp', 'psa']
  const timedMethods = { it: ['恒电位试读', "Constant-potential trial"], be: ['电解与电量', "Electrolysis and charge"], ocp: ['开路电位', "Open-circuit potential"], ecn: ['噪声与统计', "Noise and statistics"] }
  const impedanceMethods = { eis: ['扫频与相位', "Frequency sweep and phase"], impe: ['偏置与阻抗', "Bias and impedance"], impt: ['时间与阻抗', "Time and impedance"] }
  const pulseMethods = { dpa: ['两路与差值', "Two channels and difference"], ddpa: ['双差分四路', "Double differential, four channels"], tpa: ['第三脉冲', "Third pulse"], ipad: ['积分窗与电量', "Integration window and charge"] }
  const scanMethods = {
    cv: ['循环与寻峰', "Cycles and peak detection"],
    lsv: ['扫描与寻峰', "Scan and peak detection"],
    scv: ['阶梯与寻峰', "Staircase and peak detection"],
    tafel: ['去程与回程', "Forward and reverse scan"],
    dpv: ['脉冲差值', "Pulse difference"],
    npv: ['末端采样', "End-point sampling"],
    dnpv: ['双脉冲差值', "Double pulse difference"],
    swv: ['正向、反向与差值', "Forward, reverse and difference"],
    acv: ['基频与分量', "Fundamental and components"],
    shacv: ['二次谐波与分量', "Second harmonic and components"],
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
    const source = select([['file', streamLabel('打开 VLRX 文件…', "Open VLRX file…")]])
    if (tech in impedanceMethods)
      source.add(new Option(code(tech) + streamLabel(' · 本次设定　', " · Current settings　 ") + streamLabel(...impedanceMethods[tech]), 'impedance'))
    if (tech in pulseMethods)
      source.add(new Option(code(tech) + streamLabel(' · 本次设定　', " · Current settings　 ") + streamLabel(...pulseMethods[tech]), 'pulses'))
    if (tech in scanMethods)
      source.add(new Option(code(tech) + streamLabel(' · 本次设定　', " · Current settings　 ") + streamLabel(...scanMethods[tech]), 'sweeps'))
    if (tech in timedMethods)
      source.add(new Option(code(tech) + streamLabel(' · 本次设定　', " · Current settings　 ") + streamLabel(...timedMethods[tech]), 'timed'))
    if (staged.includes(tech)) {
      source.add(new Option(code(tech) + streamLabel(' · 本次设定　分段试读', " · Current settings · Segmented trial"), 'stages'))
    }
    if (phased.includes(tech)) {
      source.add(new Option(code(tech) + streamLabel(' · 本次设定　分时试读', " · Current settings · Phased trial"), 'phases'))
    }
    if (['istep', 'cpcr'].includes(tech)) {
      const name = code(tech) + streamLabel(' · 本次设定', " · Current settings")
      source.add(new Option(name + streamLabel('　完整接收', "　Complete reception"), 'drive'))
      source.add(new Option(name + streamLabel('　模拟越限', "　Simulate limit exceeded"), 'driveLimit'))
    }
    if (['ftacv', 'hmv'].includes(tech)) {
      source.add(
        new Option(
          code(tech) + streamLabel(' · 本次设定　', " · Current settings　 ") + (tech === 'hmv' ? streamLabel('转速调制', "Rotation-speed modulation") : streamLabel('已知谐波', "Known harmonics")),
          'modulation',
        ),
      )
    }
    for (const [group, rows] of Object.entries(groups)) {
      const section = document.createElement('optgroup')
      section.label = typeof uiLanguage === 'undefined' ? group : uiLanguage.groupName(group)
      for (const [id, label] of rows) {
        const key = code(id)
        section.append(new Option(key + '　' + (typeof uiLanguage === 'undefined' ? label : uiLanguage.methodName(id, label)), 'method/' + key))
      }
      source.append(section)
    }
    source.add(new Option(streamLabel('中途断开　i-t 仅收到 750 个完整点', "Interrupted　i-t receives only 750 complete points"), 'truncated'))
    return source
  }
  const descriptions = {
    impedance: ['用已知电路生成电流和电压采样窗，逐点检查阻抗、相位与保存结果。试读不连接仪器。', "Generate current and voltage sample windows from a known circuit and check impedance, phase and saved results point by point. No instrument connection."],
    modulation: ['按本次设定生成模拟电流，核对采样顺序与分析结果。不会启动工作站或旋转电极。', "Generate simulated current using the current settings to check sampling order and analysis. No workstation start or electrode rotation."],
    drive: ['使用本次设定的电流、时序和电位限值。合成电位只用于测试，不能预测样品响应。', "Use the current, timing and potential limits specified here. Synthetic potentials are test data only, not predictions of sample response."],
    driveLimit:
      ['在约三分之二处插入一个越限读数，检查曲线是否在前一个有效点结束。越限详情单独保存。此处不测试硬件停机。', "Insert a limit-exceeding reading about two-thirds through the trial; check that the trace stops at the previous valid point. Limit details are saved separately. This does not test hardware shutdown."],
    SWV: ['可分别查看正向、反向电流或差值。所有通道会同步保存。', "View forward current, reverse current or difference separately. All channels are saved together."],
    'i-t': ['第 351 点带有溢出标志，可在原始数据表中检查。', "Point 351 has an overflow flag, visible in the raw data table."],
    truncated: ['合成信号在第 751 点中断。程序只保留此前完整的采样点。', "Synthetic signal interrupted at point 751. Only preceding complete sample points are retained."],
    IMP: ['阻抗谱采用 12 Ω 串联 180 Ω 与 80 µF 的并联支路。', "Impedance spectrum uses 12 Ω in series with a parallel 180 Ω and 80 µF branch."],
    IMPT: ['20 Hz 下观察并联电阻随时间减小的过程。', "Observe the parallel resistance decreasing over time at 20 Hz."],
    IMPE: ['20 Hz 下观察并联电阻随电位变化的过程。', "Observe parallel resistance varying with potential at 20 Hz."],
    CV: ['1 kΩ 电阻往返扫描。电流按原始电位计算，切换 RHE 时只平移电位轴。', "Forward and reverse sweep on a 1 kΩ resistor. Current is calculated from raw potential; RHE conversion shifts only the potential axis."],
    LSV: ['1 kΩ 电阻单向扫描。每变化 0.1 V，电流变化约 0.1 mA。', "One-way sweep on a 1 kΩ resistor. Current changes about 0.1 mA for each 0.1 V change."],
    OCPT: ['观察电位逐渐稳定的过程。图上换算到 RHE，原始记录保留参比电位。', "Observe the potential stabilizing. The plot converts to RHE; the original record retains reference potential."],
    SSF: ['本例只演示一个扫描段。', "This example demonstrates a single scan segment."],
    ECN: ['选择一路绘图，电流和电压同步保存。右侧同时计算两路噪声统计。', "Choose one channel for plotting; current and potential are saved together. Noise statistics are calculated for both channels."],
    file: ['跟随写入时，程序等到当前块完整并通过校验后才更新曲线。可随时手动结束。', "When following writes, update only after a complete block passes validation. Stop manually at any time."],
  }

  const trialDescription = (pair) => pair ? streamLabel(...pair) : ''

  function open(method) {
    if (watching) throw Error(streamLabel('请先停止目录监测', "Stop folder monitoring first"))
    if (playing) throw Error(streamLabel('请先结束当前记录', "Finish the current record first"))
    const pane = el('div', '')
    pane.id = 'inputPane'
    const source = sourceMenu()
    const summary = el('div', '')
    summary.className = 'streamSummary'
    const name = el('strong', '')
    const meta = el('span', '')
    summary.append(name, meta)
    const choose = btn(streamLabel('另选文件…', "Choose another file…"), () => inspect('file'))
    const channel = el('select', '')
    const speed = select([
      ['6', streamLabel('约 6 秒', "About 6 s")],
      ['15', streamLabel('约 15 秒', "About 15 s")],
      ['30', streamLabel('约 30 秒', "About 30 s")],
      ['0', streamLabel('尽快读完', "Read as quickly as possible")],
      ['follow', streamLabel('跟随文件写入', "Follow file writes")],
    ])
    speed.value = '15'
    const idle = select([
      ['0', streamLabel('等到手动结束', "Wait for manual stop")],
      ['5', streamLabel('5 秒无完整新点', "No complete new point for 5 s")],
      ['30', streamLabel('30 秒无完整新点', "No complete new point for 30 s")],
      ['120', streamLabel('2 分钟无完整新点', "No complete new point for 2 min")],
      ['600', streamLabel('10 分钟无完整新点', "No complete new point for 10 min")],
      ['3600', streamLabel('1 小时无完整新点', "No complete new point for 1 h")],
    ])
    const deadline = field(streamLabel('停止跟随', "Stop following"), 'inputIdle', idle)
    deadline.hidden = true
    speed.onchange = () => {
      deadline.hidden = speed.value !== 'follow'
    }
    const mode = select([
      ['raw', streamLabel('曲线与极值', "Trace and extrema")],
      ['autopeak', streamLabel('自动寻峰', "Automatic peak detection")],
      ['chargeTime', streamLabel('累积电量', "Accumulated charge")],
      ['currentRatio', streamLabel('电流比', "Current ratio")],
    ])
    const note = el('p', '')
    const reference = el('p', '')
    reference.className = 'streamReference'
    const start = btn(streamLabel('开始离线接收', "Start offline reception"), begin)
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
        ? streamLabel('曲线与阶段统计', "Trace and phase statistics")
        : input.stageNote
          ? streamLabel('曲线与分段响应', "Trace and segment response")
          : input.method === 'ECN'
            ? streamLabel('曲线与噪声统计', "Trace and noise statistics")
            : streamLabel('曲线与极值', "Trace and extrema")
      while (mode.options.length > 4) mode.remove(4)
      if (row.kind === 'Z') {
        mode.options[0].textContent = streamLabel('Nyquist · 复平面', "Nyquist · Complex plane")
        mode.add(new Option(streamLabel('Bode · 幅值', "Bode · Magnitude"), 'bode'))
        mode.add(new Option(streamLabel('Bode · 相位', "Bode · Phase"), 'phase'))
        mode.add(new Option(streamLabel('Bode · 负相位', "Bode · Negative phase"), 'negative'))
      }
      if (row.net) mode.add(new Option(streamLabel('原电量与净电量', "Original and net charge"), 'netCharge'))
      if (row.pulseMode) {
        mode.add(
          new Option(row.pulseMode === 'pulsePairs' ? streamLabel('两组差值', "Two difference channels") : streamLabel('采样窗与整周期电量', "Sampling-window and full-cycle charge"), row.pulseMode),
        )
        if (previous === 'pulses') mode.value = row.pulseMode
      }
      if (row.fourier) {
        mode.add(new Option(streamLabel('全部谐波峰值', "All harmonic peaks"), 'ft/all'))
        if (row.fourier.points >= 16) mode.add(new Option(streamLabel('漂移与谐波联合拟合', "Joint drift and harmonic fit"), 'ft/joint'))
        for (let k = 1; k <= row.fourier.bands; k++) {
          const hz = +(row.fourier.hz * k).toPrecision(6)
          mode.add(new Option(k + 'f · ' + hz + streamLabel(' Hz 峰值', " Hz peak"), 'ft/h' + k))
        }
        for (const [id, label] of [
          ['dc', streamLabel('直流均值', "DC mean")],
          ['rms', streamLabel('交流有效值', "AC RMS")],
          ['spectrum', streamLabel('单边频谱', "One-sided spectrum")],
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
        ? streamLabel('按原始电位显示，不换算 RHE', "Show raw potential; no RHE conversion")
        : !complete
          ? streamLabel('参比条件未齐，按原始电位显示', "Reference conditions incomplete; show raw potential")
          : kind.value === 'total'
            ? streamLabel('按主界面总偏移 ', "Use main-screen total offset ") + $('offset').value + streamLabel(' V 换算至 RHE', " V for RHE conversion")
            : [electrode, 'pH ' + $('ph').value, $('temp').value + ' °C', streamLabel('换算至 RHE', "Convert to RHE")].join('　')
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
          input.origin === 'synthetic' ? streamLabel('合成自检', "Synthetic self-test") : streamLabel('外部字节 · 未验证', "External bytes · Unverified"),
          input.planned.toLocaleString() + streamLabel(' 点', " points"),
          input.channels.length + streamLabel(' 路全部保存', " channels saved"),
        ].join('　')
        choose.hidden = !input.file
        const explanation = input.phaseNote || input.stageNote || input.trialNote
        note.textContent = explanation
          ? explanation + streamLabel(' 仅用于检查时序和分析，不预测样品响应。', " For checking timing and analysis only; no prediction of sample response.")
          : custom
            ? trialDescription(descriptions[key])
            : input.file
              ? trialDescription(descriptions.file)
              : [
                  trialDescription(descriptions[key === 'truncated' ? key : input.method]),
                  streamLabel('示例使用固定采样参数，不预测当前实验的结果。', "Examples use fixed sampling settings and do not predict results of the current experiment."),
                ]
                  .filter(Boolean)
                  .join(' ')
        channel.replaceChildren()
        if (input.phaseNote && input.channels.length > 1) channel.add(new Option(streamLabel('跟随阶段自动切换', "Follow phases automatically"), -1))
        input.channels.forEach(({ label, kind }, i) => {
          const count = input.lengths?.[i]
          const title = [label, types[kind] || kind, count && count.toLocaleString() + streamLabel(' 点', " points")]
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
    actions.append(el('span', streamLabel('只读测试数据，不连接仪器', "Read-only test data; no instrument connection")), start)
    pane.append(
      field(streamLabel('输入来源', "Input source"), 'inputSource', source),
      summary,
      choose,
      field(streamLabel('显示通道', "Display channel"), 'inputChannel', channel),
      field(streamLabel('同步分析', "Concurrent analysis"), 'inputMode', mode),
      field(streamLabel('读取速度', "Read speed"), 'inputSpeed', speed),
      deadline,
      reference,
      note,
      actions,
    )
    dialog(streamLabel('离线分块接收', "Offline block reception"), [pane])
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
      menu.add(new Option(streamLabel('跟随阶段', "Follow phases"), -1), 0)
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
          if (run.applied !== next) status(streamLabel('正在切换显示通道 · 全部通道继续记录', "Switching display channel · All channels continue recording"))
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
      status(streamLabel('正在显示 ', "Displaying ") + label + streamLabel(' · 全部通道继续记录', " · All channels continue recording"))
    }
    if (info.revision >= active.until) active.until = 0
    if (!active.pending && !active.until) {
      active.menu = info.capture.followPhase ? -1 : (info.capture.requested ?? selected)
      menu.value = String(active.menu)
    }
    if (info.capture.phased || info.capture.independent) {
      const s = info.capture
      if (s.counts[selected] >= 2 && !axes?.stages?.phased) {
        setShiftLabel(s.shift === ''
          ? () => streamLabel('原始电位 · 不换算 RHE', "Raw potential · No RHE conversion")
          : s.shift == null
            ? () => streamLabel('电流通道', "Current channel")
            : () => streamLabel('RHE = E参比 ', "RHE = E_ref ") + signed(+s.shift) + ' V')
      }
      for (const option of menu.options) {
        option.disabled = +option.value >= 0 && info.capture.counts[+option.value] < 2
      }
    }
    menu.disabled =
      !!active.pending || !!active.until || info.points < 2 || paused || livePending || !!liveIssue
  }

  async function present(reply, last, device = false) {
    lastProgress = null
    active = {
      last,
      offset: reply.offset,
      device,
      record: reply.record,
      noise: device && reply.options.capture?.method === 'ECN',
      sample: ['sample-usb', 'sample-transport-replay'].includes(reply.options.capture?.origin),
      replay: reply.options.capture?.origin === 'sample-transport-replay',
      we1: ['we1-live','we1-impedance','we1-program'].includes(reply.options.capture?.origin),
      internal: reply.options.capture?.origin === 'internal',
    }
    $('box').close()
    try {
      presentRecord(reply.files, reply.ids, reply.options)
      liveChannels(reply)
      startPlayback(reply.record)
      setShiftLabel(active.internal
        ? () => streamLabel('内置电阻 · 不换算 RHE', "Internal resistor · No RHE conversion")
        : reply.options.basis === 'original'
          ? () => streamLabel('原始电位 · 不换算 RHE', "Raw potential · No RHE conversion")
          : !reply.options.shift
            ? () => streamLabel('当前数据不换算电位', "No potential conversion for current data")
            : () => streamLabel('RHE = E参比 ', "RHE = E_ref ") + signed(+reply.options.shift) + ' V')
      $('files').children[reply.ids[0]]?.scrollIntoView({ block: 'nearest' })
    } catch (e) {
      const stopped = await api('end')
      finish(stopped)
      throw e
    }
  }

  function setShiftLabel(label) {
    active.shiftLabel = label
    text('shift', label())
  }

  function phaseSummary(s) {
    return s.counts.map((n, i) => s.labels[i] + ' ' + n.toLocaleString()).join(' / ')
  }

  // This is deliberately non-modal: the red Stop button must remain reachable.
  let cutoffPanel = null
  function closeCutoff() {
    if (cutoffPanel) {
      cutoffPanel.remove()
      cutoffPanel = null
      $('operatorStop').setAttribute('aria-expanded', 'false')
    }
  }

  function cutoffTitle(rule) {
    if (!rule || rule.mode === 'off') return ''
    return rule.mode === 'charge' ? '|Q| ≥ ' + rule.value + ' C'
      : '|I| ' + (rule.mode === 'above' ? '≥ ' : '≤ ') + Number((rule.value * 1000).toPrecision(12)) + ' mA'
  }

  function cutoffButton(control) {
    const toggle = $('operatorStop')
    if (!toggle) return
    if (!active?.device || !active.sample || !control) {
      toggle.hidden = true
      closeCutoff()
      return
    }
    if (active.control && active.control.revision > control.revision) {
      control = { ...active.control, editable: !!control.editable && active.control.editable }
    }
    active.control = control
    const label = cutoffTitle(control.latest)
    toggle.hidden = false
    toggle.disabled = !control.editable
    toggle.textContent = label || streamLabel('运行截止…', 'Run cutoff…')
    toggle.title = !control.editable
      ? streamLabel('正式段收到完整读数后可设置', 'Available after the first main-stage reading')
      : streamLabel('修改或撤销本次附加截止条件', 'Change or clear this temporary cutoff')
    toggle.onclick = () => cutoffPanel ? closeCutoff() : editCutoff(toggle)
    if (!control.editable) closeCutoff()
  }

  function editCutoff(toggle) {
    const run = active
    const control = run?.control
    if (!control?.editable) return
    const t = streamLabel
    const panel = el('div', '')
    panel.id = 'operatorStopPanel'
    panel.setAttribute('role', 'group')
    const heading = t('本次运行截止', 'Temporary run cutoff')
    panel.setAttribute('aria-label', heading)
    const mode = select([
      ['charge', t('累计电量 |Q| ≥', 'Signed total |Q| ≥')],
      ['above', t('电流 |I| ≥', 'Current |I| ≥')],
      ['below', t('电流 |I| ≤', 'Current |I| ≤')],
    ])
    mode.setAttribute('aria-label', t('截止条件', 'Stop condition'))
    const value = el('input', '')
    value.inputMode = 'decimal'
    value.type = 'number'
    value.step = 'any'
    value.min = '0'
    const unit = el('span', '')
    const fields = el('div', '')
    fields.append(mode, value, unit)
    const enabled = !!cutoffTitle(control.latest)
    mode.value = enabled ? control.latest.mode : 'charge'
    function changeMode() {
      unit.textContent = mode.value === 'charge' ? 'C' : 'mA'
      value.setAttribute('aria-label', t('截止值 / ', 'Threshold / ') + unit.textContent)
      value.value = enabled && mode.value === control.latest.mode
        ? String(control.latest.value * (mode.value === 'charge' ? 1 : 1000)) : ''
    }
    mode.onchange = changeMode
    changeMode()
    const message = el('small', '')
    message.setAttribute('role', 'alert')
    const save = btn(t('应用', 'Apply'), () => update(false))
    const clear = btn(t('撤销条件', 'Clear rule'), () => update(true))
    clear.hidden = !enabled
    async function update(remove) {
      const level = Number(value.value)
      if (!remove && (!value.value.trim() || !Number.isFinite(level))) {
        message.textContent = t('请填写有效的截止值', 'Enter a valid threshold')
        return
      }
      if (run !== active || panel !== cutoffPanel || save.disabled) return
      save.disabled = clear.disabled = true
      try {
        const updated = await api('operatorStop', {
          record: run.record, revision: control.revision, mode: remove ? 'off' : mode.value,
          value: remove ? null : level / (mode.value === 'charge' ? 1 : 1000),
        })
        if (run !== active) return
        if (panel === cutoffPanel) closeCutoff()
        cutoffButton(updated)
        status(remove ? t('已撤销本次附加截止条件', 'Temporary cutoff cleared')
          : cutoffTitle(updated.latest) + t(' · 从正式段第 ', ' · Effective at main-stage reading ') +
            (updated.latest.after + 1) + t(' 点起判断', ''))
      } catch (e) {
        message.textContent = e.message
        save.disabled = clear.disabled = false
      }
    }
    const actions = el('div', '')
    actions.append(clear, btn(t('取消', 'Cancel'), closeCutoff), save)
    save.className = 'primary'
    panel.append(el('strong', heading), fields,
      el('small', t('从下个完整记录窗起判断。电流取窗平均，电量按正式段有符号累计。原计划和电流保护保持有效。触发即停止本次及后续队列。',
        'Checked at the next complete window using its mean current or signed charge from the main-stage start. Original cutoffs and protection remain active. Stops the queue.')),
      message, actions)
    panel.onkeydown = event => {
      if (event.key === 'Escape') closeCutoff()
      if (event.key === 'Enter' && event.target === value) save.click()
    }
    document.body.append(panel)
    cutoffPanel = panel
    toggle.setAttribute('aria-expanded', 'true')
    const anchor = toggle.getBoundingClientRect()
    panel.style.left = Math.max(8, Math.min(anchor.left, window.innerWidth - panel.offsetWidth - 8)) + 'px'
    panel.style.bottom = Math.max(8, window.innerHeight - anchor.top + 6) + 'px'
    value.focus()
  }

  function reverseButton(control) {
    const button = $('manualReverse')
    if (!button) return
    const run = active
    button.hidden = !run?.device || !run.sample || !control
    if (button.hidden) return
    const t = streamLabel
    if (run.turn && run.turn.revision > control.revision) control = run.turn
    run.turn = control
    const { revision, segment, segments, applied, state } = control
    button.disabled = !control.editable || !!run.requestingTurn
    button.textContent = state === 'queued' || state === 'sending'
      ? t('等待完整采样点', 'Awaiting sample')
      : state === 'draining'
        ? t('反扫已发，接收中', 'Sent, draining')
        : segment >= segments
          ? t('反扫结束末段', 'End final leg')
          : t('反扫', 'Reverse scan') + (applied ? ' · ' + segment + '/' + segments : '')
    button.title = (state === 'late' ? t('上次已错过当前段，未发令。', 'Previous leg ended before the command was sent. ') : '') +
      t('每次反扫消耗一段，按接收队列推算转向点，无独立回执。提前结束会停止后续序列。',
        'Each turn uses one leg. The host infers the turn from the receive queue without device acknowledgement. Early completion stops the sequence.')
    button.onclick = async () => {
      if (run !== active || button.disabled || button.hidden) return
      button.disabled = run.requestingTurn = true
      try {
        const updated = await api('manualReverse', { record: run.record, revision, segment })
        if (active === run) run.turn = updated
      } catch (e) {
        if (active === run) status(e.message)
      } finally {
        run.requestingTurn = false
        if (active === run && !button.hidden) reverseButton(run.turn)
      }
    }
  }

  function pauseButton(control) {
    const button = $('manualPause')
    const run = active
    if (!button) return
    button.hidden = !run?.device || !run.sample || !control
    if (button.hidden) return
    const t = streamLabel
    if (run.pause && run.pause.revision > control.revision) control = run.pause
    run.pause = control
    const { revision, action, phase, held } = control
    button.disabled = !action || !!run.requestingPause
    button.textContent = control.cutoff
      ? t('截止保护中', 'Cutoff active')
      : phase === 'pausePending'
      ? t('等待采样窗', 'Awaiting sample')
      : phase === 'resumePending' || phase === 'resuming'
        ? t('恢复中…', 'Resuming…')
        : held ? t('恢复采集', 'Resume acquisition') : t('暂停采集', 'Pause acquisition')
    button.title = control.cutoff
      ? t('已设电流或电量截止，需要连续接收读数，不能暂停。', 'Current or charge cutoff requires uninterrupted readings. Pause is unavailable.')
      : t('暂停后电极仍可能带电。指令无独立回执，无读数时无法核查电流或电量。要结束请点停止。',
        'The cell may remain live. There is no acknowledgement. Without readings, current and charge cannot be checked. Use Stop to end the run.')
    button.onclick = async () => {
      if (run !== active || button.disabled || button.hidden || !action) return
      button.disabled = run.requestingPause = true
      try {
        const update = await api('manualPause', { record: run.record, revision, action })
        if (run === active && update.revision > run.pause.revision) run.pause = update
      } catch (e) {
        if (run === active) status(e.message)
      } finally {
        run.requestingPause = false
        if (run === active && !button.hidden) pauseButton(run.pause)
      }
    }
  }

  function originButtons(control) {
    const run = active
    if (control && run?.origin?.revision > control.revision) control = run.origin
    if (control && run) run.origin = control
    for (const [id, axis] of [['zeroCurrent', 'current'], ['zeroTime', 'time']]) {
      const button = $(id)
      if (!button) continue
      button.hidden = !run?.device || !run.sample || !control
      if (button.hidden) continue
      button.disabled = !control.editable || !!run.settingOrigin
      button.title = streamLabel(
        '以最新完整点为零，仅改变相对读数。原曲线、输出、保护和结束时间不变。',
        'Use the latest complete point for relative readings only. Trace, output, limits and end time stay unchanged.',
      )
      button.onclick = async () => {
        if (run !== active || button.disabled || button.hidden || run.settingOrigin) return
        run.settingOrigin = true
        originButtons(control)
        try {
          const update = await api('runtimeOrigin', { record: run.record, revision: control.revision, axis })
          if (run === active) run.origin = update
        } catch (e) {
          if (run === active) status(e.message)
        } finally {
          run.settingOrigin = false
          if (run === active && !button.hidden) originButtons(run.origin)
        }
      }
    }
    if (!control?.revision) return ''
    return streamLabel('相对读数', 'Relative') + ' ' + control.time_s.toFixed(6) +
      ' s · ' + control.current_A.toPrecision(6) + ' A'
  }

  function progressText(info) {
    cutoffButton(info.capture?.operatorStop)
    reverseButton(info.capture?.manualReverse)
    pauseButton(info.capture?.manualPause)
    if (typeof showCurrentScales === "function") showCurrentScales(info.scaleView, info.scaleViewIssue)
    const s = info.capture
    const pauseNotice = s.manualPause && active.pause?.held
      ? streamLabel('暂停指令已发，电极仍可能带电。无读数时无法核查电流和电量。',
        'Pause sent. Cell may remain live. No current or charge checks without readings.')
      : ''
    const count = info.points.toLocaleString()
    const measurement = liveMeasurementText(info.readout)
    const timing = s.timedWindow
    const seconds = x => x.toLocaleString(undefined, { maximumFractionDigits: 3 }) + ' s'
    const action = active.device
      ? (active.sample
        ? (active.replay ? streamLabel('样品传输回放', 'Sample replay') : streamLabel('样品测量', 'Sample measurement'))
        : streamNotice(s.waiting) ||
        (active.we1
          ? streamLabel('WE1 台架采集', "WE1 bench acquisition")
          : active.internal
            ? streamLabel('内置电阻', "Internal resistor")
            : active.noise
              ? streamLabel('断夹电流', "Disconnected-clip current")
              : streamLabel('USB 空载采集', "USB unloaded acquisition")))
      : paused
        ? streamLabel('读取暂停', "Reading paused")
        : s.waiting
          ? streamLabel('等待写入', "Waiting for writes")
          : streamLabel('离线接收', "Offline reception")
    const separate = s.phased || s.independent
    const waiting = separate && !s.followPhase && s.channel !== s.requested
    text(
      'source',
      action + ' · ' + s.method + ' · ' + (waiting ? streamLabel('等候', "Waiting for ") + s.labels[s.requested] : count + streamLabel(' 点', " points")),
    )
    text(
      'live',
      [
        pauseNotice,
        originButtons(s.runtimeOrigin),
        active.sample && s.waiting ? streamNotice(s.waiting) : measurement.text,
        streamLabel('已存 ', "Saved ") +
          count +
          (Number.isSafeInteger(info.total) ? ' / ' + info.total.toLocaleString() : '') +
          streamLabel(' 点', " points"),
        timing ? streamLabel('已收 ', 'Received ') + timing.complete.toLocaleString() + streamLabel(' 个完整窗', ' complete windows') : '',
        timing ? streamLabel('逻辑时间 ', 'Logical time ') + seconds(timing.logical) + ' / ' + seconds(timing.target) : '',
        separate ? phaseSummary(s) : Number.isFinite(info.readout?.auxiliaryVoltage?.value ?? info.readout?.controlCurrent?.value)
          ? streamLabel('2 路输入 · 1 条主曲线', '2 inputs · 1 primary curve')
          : s.channels + streamLabel(' 路', " channels"),
        s.waiting && s.pendingBytes ? streamLabel('下个点 ', "Next point ") + s.pendingBytes + '/' + s.sampleBytes + streamLabel(' 字节', " bytes") : '',
        s.waiting && s.remaining != null && !paused ? streamLabel('等待上限还剩 ', "Wait limit remaining ") + s.remaining + streamLabel(' 秒', " s") : '',
        s.overflows ? streamLabel('溢出 ', "Overflow: ") + s.overflows + streamLabel(' 点', " points") : '',
        info.saved ? info.saved + streamLabel(' 次已保存分析标记', " saved analysis markers") : '',
        info.draft ? streamLabel('分析草稿未保存', "Analysis draft unsaved") : '',
        info.savePending ? streamLabel('标记正在落盘', "Saving marker") : '',
      ]
        .filter(Boolean)
        .join(' · '),
    )
    $('live').title = [
      pauseNotice,
      measurement.detail,
      timing ? streamLabel('末窗实收时间 ', 'Last window received at ') + seconds(timing.elapsed) : '',
      streamNotice(info.readoutIssue),
      streamNotice(s.waiting) || (active.device ? streamLabel('原始读数与到达时间逐点保存', "Raw readings and arrival time saved point by point") : streamLabel('已校验 ', "Verified ") + s.blocks + streamLabel(' 个输入块', " input blocks")),
    ]
      .filter(Boolean)
      .join('；')
  }

  function progress(info) {
    if (!active) return
    lastProgress = info
    progressText(info)
    const s = info.capture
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
    const { last, offset, device, internal, noise, we1, sample, replay } = active
    active = null
    cutoffButton(null)
    originButtons(null)
    reverseButton(null)
    pauseButton(null)
    lastProgress = null
    if (typeof showCurrentScales === "function") showCurrentScales(null)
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
    const fallback = info?.raw && info?.waiting ? streamLabel('保留原始曲线。', "Raw traces retained. ") + streamNotice(info.waiting) : ''
    const problem = info?.error || info?.capture?.issue || fallback
    const count = info?.points?.toLocaleString() || '0'
    const isolated = info?.points > 1 && info?.capture?.phased && info.capture.counts?.every(n => n < 2)
    const single = device && !data && (info?.points === 1 || isolated) && !info?.error
    const we1Saved = we1 && info?.savedFile
    const terminal = terminalMeasurementText(info)
    const preStop = info?.state === 'stopped' && info?.capture?.preStopped === true
      ? streamLabel('预电解已停止｜正式电解未启动', 'Pre-electrolysis stopped | Main electrolysis not started')
      : ''
    const holdStop = info?.state === 'stopped' && info?.capture?.quietStopped === true
      ? streamLabel('静置已停止，正式采集未启动', 'Hold stopped. Measurement did not start.')
      : ''
    const sweepStop = info?.state === 'stopped' && info?.capture?.sweepEmpty === true
      ? streamLabel('扫频已停止，未收到完整频点', 'Sweep stopped before the first complete frequency point.')
      : ''
    const adcStop = info?.state === 'stopped' && info?.capture?.adcEmpty === true
      ? streamLabel('已停止，未收到完整采样点', 'Stopped before the first complete reading.')
      : ''
    const fragment = info?.capture?.unfinishedBytes
    const partial = fragment
      ? streamLabel(' · 末窗 ', ' · ') + fragment + streamLabel(' 字节另存，未计入曲线', ' bytes saved separately from the curve')
      : ''
    const op = info?.capture?.operatorStop
    const triggered = op?.hit && !problem && !terminal.review
      ? streamLabel('本次运行截止 · 正式段第 ', 'Temporary cutoff · main-stage reading ') +
        op.hit.index + streamLabel(' 点 · ', ' · ') + cutoffTitle(op.latest)
      : ''
    const turned = info?.capture?.manualReverse?.end && info.state === 'stopped' && !problem && !terminal.review
      ? streamLabel('手动反扫后已到段数上限，序列停止', 'Leg limit reached after manual reversal. Sequence stopped.')
      : ''
    const summary = triggered || turned || holdStop || sweepStop || adcStop || preStop || (data
      ? terminal.text
      : single
        ? isolated
          ? streamLabel('已保存分时读数', 'Separate readings saved')
          : streamLabel('已保存单个读数', "Single reading saved")
        : we1Saved
          ? streamLabel('已保存检查记录', "Check record saved")
          : streamLabel('未生成记录', "No record generated"))
    const overflow = info?.capture?.overflows
    const warning = overflow ? streamLabel(' · 溢出 ', " · Overflow: ") + overflow + streamLabel(' 点', " points") : ''
    const receipt = info?.capture
    const stopped = device && Number.isInteger(receipt?.stopAt) && Number.isInteger(receipt?.afterStop)
    const detail =
      stopped && info.points
        ? streamLabel('请求停止时已收 ', "Points received at stop request: ") +
          receipt.stopAt.toLocaleString() +
          streamLabel(' 点，收尾补收 ', " points; additional points received during close: ") +
          receipt.afterStop.toLocaleString() +
          streamLabel(' 点，共保存 ', " points; total saved: ") +
          count +
          streamLabel(' 点', " points") +
          (receipt.remainder ? streamLabel('。', ". ") + receipt.remainder : '')
        : ''
    text(
      'live',
      info?.error
        ? we1Saved
          ? streamLabel('采集需核对 · 已保留检查记录', "Acquisition requires review · Check record retained")
          : streamLabel('记录异常 · 请核对状态', "Record abnormal · Review status")
        : summary + partial + warning,
    )
    if (we1Saved || ((data || single) && !info.error)) appendRecordCopy(info.record)
    const label = sample
      ? (replay ? streamLabel('样品传输回放', 'Sample replay') : streamLabel('样品测量', 'Sample measurement'))
      : we1 ? streamLabel('WE1 台架检查', "WE1 bench check") : internal ? streamLabel('内置电阻检查', "Internal-resistor check") : noise ? streamLabel('断夹电流检查', "Disconnected-clip current check") : streamLabel('空载检查', "Unloaded-input check")
    $('live').title = [
      streamNotice(problem),
      data ? terminal.text : '',
      data ? terminal.detail : '',
      holdStop || (!data && !single && !we1Saved ? '' : device ? label + streamLabel('已写入历史记录', " saved to history") : streamLabel('离线接收记录已保存到历史', "Offline reception record saved to history")),
    ]
      .filter(Boolean)
      .join('；')
    const saved = info?.draft
      ? streamLabel('原始数据已保存 · 当前分析为未归档草稿，可手动保存分析', "Raw data saved · Current analysis is an unarchived draft; save analysis manually")
      : device
        ? label + streamLabel('已结束 · 可在历史记录中查看原码和到达时间', " ended · Raw codes and arrival time are available in history")
        : streamLabel('各通道已保存，可在历史记录中查看显式保存的标记', "All channels saved; explicitly saved markers are available in history")
    const empty = single
      ? isolated
        ? streamLabel('各通道的读数已保存，未形成曲线', 'Individual readings saved without a curve')
        : streamLabel('单点读数已保存到历史，未形成曲线', "Single reading saved to history; no trace formed")
      : we1Saved
        ? streamLabel('检查记录已保存到历史，未形成曲线', "Check record saved to history; no trace formed")
        : streamLabel('接收已结束，未形成曲线', "Reception ended; no trace formed")
    status(
      streamNotice(problem) || triggered || holdStop || sweepStop || adcStop || preStop || detail || (data && terminal.review ? terminal.text : data ? saved : empty),
      !!problem || (data && terminal.review),
    )
    if (device && problem && !info?.points && info?.capture?.diagnostic) {
      const d = info.capture.diagnostic
      const headline = el('p', streamNotice(problem))
      headline.id = 'benchFailure'
      headline.setAttribute('role', 'alert')
      const result = el('p', d.方法 + '　·　' + d.位置 + streamLabel('　·　未收到完整点', "　·　No complete points received"))
      const controls = el('p', streamLabel('退出指令', "Exit command: ") + d.退出指令 + streamLabel('　·　端口关闭', "　·　Port closure: ") + d.端口关闭)
      const file = el(
        'small',
        d.诊断文件 ? streamLabel('诊断文件　', "Diagnostic file　") + d.诊断文件 : streamLabel('诊断文件未写入，请保留本窗口信息。', "Diagnostic file was not written; retain the information in this window."),
      )
      file.style.overflowWrap = 'anywhere'
      file.style.userSelect = 'text'
      const checks = []
      const c = d.启动检查
      if (c?.kind === 'internal-1k') {
        const details = [d.失败环节]
        if (Number.isFinite(c.resistance_ohm))
          details.push(streamLabel('内阻估算 ', "Estimated internal resistance ") + c.resistance_ohm.toFixed(1) + ' Ω')
        if (Number.isFinite(c.zero_current_uA))
          details.push(streamLabel('采集档零点 ', "Acquisition-range zero ") + c.zero_current_uA.toFixed(3) + ' µA')
        checks.push(el('p', details.join('　·　')))
      }
      if (c?.kind === 'ecn-current' && Number.isFinite(c.largest_mV)) {
        checks.push(el('p', streamLabel('七项零偏中的最大绝对值 ', "Maximum absolute value of the seven zero offsets ") + c.largest_mV.toFixed(3) + ' mV'))
      }
      dialog(streamLabel('工作站检查中断', "Workstation check interrupted"), [result, headline, ...checks, controls, file])
    }
  }

  return {
    open,
    present,
    get sample() {
      return !!active?.sample
    },
    get replay() {
      return !!active?.replay
    },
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
    refreshLanguage: () => {
      if (!active) return
      if (lastProgress) progressText(lastProgress)
      if (active.shiftLabel) text('shift', active.shiftLabel())
      const option = Array.from($('liveChannel').options || []).find(row => +row.value === -1)
      if (option) option.textContent = streamLabel('跟随阶段', 'Follow phases')
    },
    syncChannel,
    finish,
    get active() {
      return !!active
    },
  }
})()

// Invoked by the shell language setting; presentation only. It neither
// starts a new reception nor reconfigures an active acquisition.
function refreshLiveLanguage() {
  signalInput.refreshLanguage()
  if (typeof folderMonitor !== 'undefined') folderMonitor.refreshLanguage?.()
}
