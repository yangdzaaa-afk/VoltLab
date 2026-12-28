'use strict'

async function ports() {
  dialog('CHI660E · USB 串口', [el('p', '正在读取本机设备列表…')])
  const [report, choices] = await api('ports')
  if (!$('box').open) return
  const nodes = [
    el('p', report),
    el('p', '串口列表仅反映本机。未接通实验采集，不能通过此界面开始或停止实验。'),
  ]
  if (choices.length) {
    const port = select([['', '请选择'], ...choices.map((v) => [v, v])])
    const baud = select([
      ['', '请选择'],
      ['115200', '115200'],
      ['19200', '19200'],
    ])
    nodes.push(
      line('已核实的仪器端口', port),
      line('波特率', baud),
      el(
        'p',
        '测试会主动发送 55 和 AA 两个握手字节。请先确认设备为空闲的 660E，断开电解池，关闭其他串口程序。',
      ),
      btn('测试握手', async () => {
        if (!port.value || !baud.value) throw Error('请选择端口和速率')
        if (!confirm('确认所选端口属于空闲的 CHI660E 并发送握手？')) return
        text('feedback', await api('probe', { port: port.value, baud: +baud.value, confirmed: true }))
      }),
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
    $('options').reset()
    mode('raw')
    panel(false)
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
    el('p', '这里只读所选配置。它可能和历史数据采集时的设置不同，不会改变原厂文件或仪器。'),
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
function tools() {
  dialog('工作台设置', [
    btn('图形与坐标轴', () => {
      $('box').close()
      panel(true)
    }),
    btn('批量转换 BIN…', convertBin),
    btn('恢复中断的实验…', recoveryDialog),
    btn('查看原厂设置…', inspectPreferences),
    btn('离线分块接收…', signalInput.open),
    btn('离线接收核对…', receiveTests),
    btn('USB 端口检查', ports),
    btn('使用帮助与公式试算　F1', () => helpDesk.open('start')),
    el('p', '期刊图使用本机预设，图形设置中可以选择单栏或双栏，也可自定坐标范围。'),
    el('p', '回放来自已打开的数据，回放时自动保存在本机。工作站尚未接通实验采集。'),
    el('p', '预置参比按 0–60 °C 表值插算。实测总偏移已含 pH 项，不再重复换算。'),
  ])
}
