'use strict'

function betweenRuns(settings) {
  if (settings.cellBetween === true) return '开，需核实输出是否仍接通'
  return settings.cellBetween === false ? '关' : '未知'
}

async function ports() {
  const loading = el('p', '正在读取本机设备列表…')
  dialog('CHI660E · USB 串口', [loading])
  const [report, choices] = await api('ports')
  if (!$('box').open || !loading.isConnected) return
  const profile = el('p', '')
  profile.hidden = true
  const nodes = [
    el('p', report),
    btn('工作站检查与方法进度…', instrumentDialog),
    el('p', '下方诊断使用本机 USB 串口。实测前请保持电极夹脱离电解池。'),
    btn('对照原厂 CFG…', async () => {
      const data = await api('preferences')
      if (!data) return
      const [file, settings] = data
      const { link } = settings
      profile.hidden = false
      profile.textContent = link
        ? file +
          ' 保存的是 ' +
          link.port +
          ' · ' +
          link.baud +
          ' baud。' +
          (choices.includes(link.port)
            ? '本机有同名候选端口，仍需核对设备。'
            : '本机未检测到同名候选端口。')
        : file + ' 未提供可识别的端口和速率。'
      profile.textContent +=
        ' 实验间保持连接设为' + betweenRuns(settings) + '。保存值不能证明当前输出状态。'
    }),
    profile,
  ]
  if (choices.length) {
    const port = select([['', '请选择'], ...choices.map((v) => [v, v])])
    const baud = select([
      ['', '请选择'],
      ['115200', '115200'],
      ['19200', '19200'],
    ])
    const result = el('p', '')
    result.setAttribute('role', 'status')
    result.hidden = true
    const table = el('table', '')
    table.hidden = true
    port.onchange = baud.onchange = () => {
      result.hidden = table.hidden = true
    }
    const check = btn('仅测试握手', () => run(false))
    const query = btn('读取固件版本', () => run(true))
    const readAdc = btn('查看已存 ADC 系数', () => run(false, true))
    async function run(firmware, adc = false) {
      if (!port.value || !baud.value) throw Error('请选择端口和速率')
      const action = adc
        ? '只读取已存标定记录，不执行校准'
        : firmware
          ? '握手后查询固件版本'
          : '仅发送握手'
      if (!confirm('确认 ' + port.value + ' 属于空闲且已断开电解池的 CHI660E，' + action + '？')) return
      readAdc.disabled = query.disabled = check.disabled = port.disabled = baud.disabled = true
      result.hidden = table.hidden = true
      try {
        const trace = await api('probe', {
          port: port.value,
          baud: +baud.value,
          confirmed: true,
          firmware,
          adc,
        })
        const times = adc
          ? trace.adc.ms.map((ms, i) => (i ? '记录 ' : '首项 ') + ms.toFixed(2) + ' ms')
          : trace.frames.map((row) => row.rx + ' 回显 ' + row.ms.toFixed(2) + ' ms')
        if (trace.firmware) times.push('查询 ' + trace.firmware.ms.toFixed(2) + ' ms')
        if (trace.adc) {
          table.replaceChildren()
          const header = table.insertRow()
          for (const label of ['输入', '满标度 / V', '零点 / mV', '增益']) header.append(el('th', label))
          for (const row of trace.adc.rows) {
            const tr = table.insertRow()
            for (const v of [row.channel, row.span, (row.zero * 1000).toFixed(4), row.gain.toFixed(7)]) {
              tr.insertCell().textContent = v
            }
          }
          table.hidden = false
        }
        result.textContent =
          [trace.port, trace.baud + ' baud', ...times].join(' · ') + '。' + trace.summary
        result.hidden = false
      } finally {
        readAdc.disabled = query.disabled = check.disabled = port.disabled = baud.disabled = false
      }
    }
    nodes.push(
      line('候选端口', port),
      line('波特率', baud),
      el(
        'p',
        '以下检查都会主动握手。请先确认仪器空闲、已断开电解池并关闭其他串口程序。读取的系数仅供查看，不会套用到历史数据。',
      ),
      check,
      query,
      readAdc,
      result,
      table,
    )
  }
  $('body').replaceChildren(...nodes)
}
async function importFiles(retrieve = false, noise = null, test = null) {
  const [list, errors] = test
    ? await api('receiveTest', test)
    : await api(retrieve ? 'retrieve' : 'open', retrieve ? { noise } : null)
  if (list.length === files.length && !errors.length) return
  if ($('box').open) $('box').close()
  await stop()
  showImported(list, errors, test)
}
function showImported(list, errors, test = null) {
  const added = list.slice(files.length)
  const first = added[0]?.[1]
  const ids = added.length
    ? added.flatMap(([name, k, , , m], i) =>
        k === first && m === added[0][4] && primary(name) ? [files.length + i] : [],
      )
    : checked()
  if (added.length && !ids.length) ids.push(files.length)
  if (added.length) {
    associate(null)
    resetAnalysis()
    text(
      'live',
      test
        ? '接收自检 · 合成信号'
        : added.some((a) => a[0].includes(' · 恢复片段'))
          ? '已取出完整行 · 未确认实验结束'
          : '文件分析 · 请核对参比和标度',
    )
  }
  drawFiles(list, ids, errors)
}
function recoveryDialog() {
  const noise = select([
    ['', '按方法识别'],
    ['I', 'ECN · 电流'],
    ['V', 'ECN · 电压'],
    ['IV', 'ECN · 双通道'],
  ])
  const choose = btn('选择 .tmp 记录…', () => importFiles(true, noise.value || null))
  choose.className = 'primary'
  dialog('恢复中断的实验', [
    el(
      'p',
      '原厂的运行中保存选项开启时，程序会尝试写入 .tmp。适用于 CHI660E 21.02。下一次运行可能覆盖它。',
    ),
    el('p', '只读恢复完整行，末行残缺会注明。请核对参比、量程和采样点，记录本身不能证明实验已结束。'),
    line('ECN 需指定通道', noise),
    choose,
    el('p', '在 VoltLab 里保存的回放和分析请打开“历史记录”。'),
  ])
}
async function inspectPreferences() {
  const data = await api('preferences')
  if (!data) return
  const [file, c] = data
  const table = el('table', '')
  const sign = c.currentSign === 'anodic' ? '氧化为正' : '还原为正'
  for (const [label, value] of [
    ['保存的串口', c.link ? c.link.port + ' · ' + c.link.baud + ' baud' : '未识别'],
    ['实验间保持连接', betweenRuns(c)],
    ['正电流', sign],
    ['电位轴正向', c.positiveLeft ? '向左' : '向右'],
    ['电流轴正向', c.positiveUp ? '向上' : '向下'],
    ['运行中保存恢复数据', c.retrieve],
    ['结束后自动保存', c.autoSave],
    ['保存时附带 TXT', c.text],
    ['覆盖前提醒', c.warnOverride],
  ]) {
    const r = table.insertRow()
    r.insertCell().textContent = label
    r.insertCell().textContent = typeof value === 'boolean' ? (value ? '开' : '关') : value
  }
  const nodes = [
    el('b', file),
    table,
    el('p', '这里只读所选配置。它可能和历史数据采集时的设置不同，也无法证明当前输出已断开。'),
  ]
  if (view === 'curve' && activeKind === 'E') {
    nodes.push(
      btn('当前分析采用' + sign, () => {
        $('options').elements.currentSign.value = c.currentSign
        $('box').close()
        schedule(0)
      }),
    )
  }
  dialog('查看原厂设置', nodes)
}
function receiveTests() {
  dialog('离线接收核对', [
    el('p', '用合成的 i-t 信号模拟分批到达。第 351 点特意超过量程。中断样例在第 751 点只收到一个字节。'),
    btn('完整接收 · 1,000 点', () => importFiles(false, null, 'whole')),
    btn('中途断开 · 750 点', () => importFiles(false, null, 'truncated')),
    btn('SWV · 正向、反向与差值', () => importFiles(false, null, 'swv')),
    btn('IMP · 51 个频率', () => importFiles(false, null, 'imp')),
    el(
      'p',
      'SWV 的 240 个点按 13 字节分块。IMP 用 12 Ω 串联 180 Ω 与 80 µF 的并联电路，可在等效电路中验证。',
    ),
    btn('打开接收记录…', () => importFiles()),
    el('p', 'VLRX 是带条件说明的离线测试文件。这里不会打开串口或发送仪器命令。'),
  ])
}
async function recordRetentionSettings() {
  const profile = await api('recordRetention')
  const pending = await api('temporaryRecords')
  const keep = el('input', '')
  keep.type = 'checkbox'
  keep.checked = profile.autoKeep
  keep.setAttribute('aria-label', '自动保留新采集')
  const save = btn('保存全局设置', async () => {
    const saved = await api('setRecordRetention', { autoKeep: keep.checked })
    status(saved.autoKeep ? '已开启自动保留' : '已关闭自动保留；新采集仍写入临时恢复记录')
    await recordRetentionSettings()
  })
  const nodes = [
    el('p', '本设置对后续新采集生效，不改变已开始的采集或旧文件。'),
    line('自动保留新采集', keep),
    el(
      'p',
      '关闭之后仍逐批保存原始采样点，用于断电或异常退出后的恢复。暂时保留的结果在历史记录中可打开和另存。已有实验序列仍独立保留。',
    ),
    save,
  ]
  if (profile.warning) nodes.push(el('p', profile.warning))
  if (pending.active) nodes.push(el('p', '正在测量，请正常结束后再决定是否放弃临时记录。'))
  else if (pending.records.length) {
    nodes.push(el('p', '本窗口有 ' + pending.records.length + ' 份已结束且可放弃的临时恢复记录。'))
    for (const row of pending.records) nodes.push(el('small', row.file))
    nodes.push(
      btn('关闭窗口并放弃上述临时记录…', async () => {
        if (
          !confirm(
            '确认关闭当前窗口，并放弃上述 ' +
              pending.records.length +
              ' 份可清理的临时采集记录（含原始点、标记和分析变更）？未保存的项目修改也会丢失。其他窗口、正常归档和异常中断记录不受影响。',
          )
        )
          return
        await api('closeDiscardTemporary', { nonce: pending.nonce, confirmed: true })
      }),
    )
  } else nodes.push(el('p', '本窗口没有可明确放弃的临时记录。'))
  if (pending.retained)
    nodes.push(
      el('p', pending.retained + ' 份恢复记录因完整性未知、异常、已有保存或其他窗口使用等原因仍保留。'),
    )
  nodes.push(
    el('p', '普通关闭、系统退出、崩溃均保留恢复记录，不会自动删除。'),
    btn('返回工作台设置', tools),
  )
  dialog('记录与恢复设置', nodes)
}
function tools() {
  dialog(uiLanguage.label('工作台设置', 'Workbench settings'), [
    btn('界面语言 / Navigation language…', uiLanguage.settings),
    btn(uiLanguage.label('记录与恢复设置…', 'Record and recovery settings…'), recordRetentionSettings),
    btn(uiLanguage.label('默认导出格式…', 'Default export formats…'), exportPreferenceSettings),
    btn(uiLanguage.label('图形与坐标轴', 'Figure and axes'), () => {
      $('box').close()
      panel(true)
    }),
    btn(uiLanguage.label('批量转换 BIN…', 'Batch BIN conversion…'), convertBin),
    btn(uiLanguage.label('恢复中断的实验…', 'Recover interrupted experiment…'), recoveryDialog),
    btn(uiLanguage.label('查看原厂设置…', 'View CHI settings…'), inspectPreferences),
    btn(uiLanguage.label('离线分块接收…', 'Offline chunked reception…'), signalInput.open),
    btn(uiLanguage.label('离线接收核对…', 'Offline reception check…'), receiveTests),
    btn(uiLanguage.label('USB 端口检查', 'USB port check'), ports),
    btn(uiLanguage.label('使用帮助与公式试算　F1', 'Help and calculations　F1'), () => helpDesk.open('start')),
    el('p', '期刊图使用本机预设，图形设置中可以选择单栏或双栏，也可自定坐标范围。'),
    el('p', '回放使用已打开的数据。USB 可检查开路输入或内置电阻，请保持电极夹断开。'),
    el('p', '预置参比按 0–60 °C 表值插算。实测总偏移已含 pH 项，不再重复换算。'),
  ])
}
