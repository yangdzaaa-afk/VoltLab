const graphs = (() => {
  const pick = () => $('graphKind').value
  const fields = () => $('options').elements
  const isSet = (k, list) => list.includes(k)
  const selected = () => checked().map((i) => files[i])
  function choose() {
    const f = selected()
    const first = f[0]?.[4]
    if (f.length === 1 && ['LSV', 'TAFEL'].includes(first)) $('graphKind').value = 'rp'
    else if (first && !['CV', 'LSV'].includes(first)) $('graphKind').value = 'wave'
    else if (f.length > 1 && isSet(pick(), ['rp', 'wave'])) $('graphKind').value = 'sqrt'
  }
  function resetSpeeds() {
    for (const key of ['rates', 'graphRPM', 'graphRates']) fields()[key].value = ''
  }
  function sync(auto) {
    const on = $('mode').value === 'special'
    const k = pick(),
      speed = isSet(k, ['sqrt', 'rate', 'log']),
      rot = isSet(k, ['levich', 'kl'])
    const pair = rot && $('graphSource').value === 'pair'
    const autoInGraph = on && !pair && k !== 'rp'
    $('graphTools').hidden = !on
    $('autoOptions').hidden = !(auto || autoInGraph)
    fields().peakShape.parentElement.hidden = on && !speed
    if (!on) return
    $('currentPolarity').hidden = !autoInGraph
    $('graphSpeed').hidden = !speed
    $('graphRot').hidden = !rot
    $('graphPolar').hidden = k !== 'rp'
    $('graphFitRow').hidden = k === 'rp'
    $('graphWindow').hidden = k === 'rp'
    $('graphWave').hidden = k !== 'wave'
    text(
      'graphWindowLabel',
      (pair ? '取电流差的两个电位' : rot || k === 'wave' ? '波位窗口' : '峰位窗口') + ' / V vs RHE',
    )
    fields().graphLow.placeholder = pair ? '低电位' : '全段下限'
    fields().graphHigh.placeholder = pair ? '高电位' : '全段上限'
    const f = selected()
    const hint = speed
      ? '窗口内按采集顺序取第一个信号。扫速按左侧文件顺序填写，计算用 V/s。'
      : rot
        ? '按左侧文件顺序填写转速，用逗号隔开。采用总电流。'
        : k === 'wave'
          ? '适合稳态 S 形波，取波前切线扣除背景。窗口会同时限制波位和拟合区间。'
          : '中心留空时自动找电流过零。填入面积后，Rp 的单位为 Ω cm²。'
    text('graphGuide', hint)
    if (speed && f.length && f.every((v) => v[3])) {
      fields().graphRates.placeholder = f.map((v) => +Number(v[3]).toPrecision(5)).join(', ')
    } else fields().graphRates.placeholder = '留空读取文件记录'
  }
  function render(g, metrics, notes) {
    text('plotName', g.title)
    text('resultTitle', '特征图结果')
    text(
      'readout',
      g.title +
        '　·　' +
        g.count +
        ' 个点　·　' +
        (g.fit ? 'R² ' + g.fit[2].toFixed(6) : g.reason.split('  ·  ').at(-1)),
    )
    text('notes', '')
    const entry = (box, name, value) => {
      const row = el('div', '')
      row.append(el('small', name), el('strong', value))
      box.append(row)
    }
    const fmt = (n) => String(+Number(n).toPrecision(7))
    const card = el('article', '')
    card.append(el('b', g.title))
    if (g.resistance != null) entry(card, 'Rp', fmt(g.resistance) + ' ' + g.resistanceUnit)
    if (g.fit) {
      entry(card, '斜率', fmt(g.fit[0]))
      entry(card, '截距', fmt(g.fit[1]))
      entry(card, 'R²', g.fit[2].toFixed(6))
      card.append(el('span', '拟合系数按图上单位显示'))
    } else card.append(el('span', g.reason))
    for (const note of notes) {
      if (
        note === g.reason ||
        note.startsWith(g.title + '  ·') ||
        note.startsWith('极化电阻  ·') ||
        (g.files.length === 1 && note.startsWith(g.files[0] + '  ·'))
      )
        continue
      card.append(el('span', note.replaceAll('  ·  ', '　')))
    }
    $('notes').append(card)
    metrics.forEach((data, i) => {
      const box = el('article', '')
      box.append(el('b', (metrics.length > 1 ? i + 1 + '  ' : '') + g.files[i]))
      for (const [key, value] of Object.entries(data)) {
        if (key === '曲线' || key.startsWith('Rp /') || value == null) continue
        entry(box, key, typeof value === 'number' ? fmt(value) : value)
      }
      $('notes').append(box)
    })
  }
  for (const id of ['graphKind', 'graphSource']) $(id).addEventListener('input', () => sync(false))
  return { choose, sync, resetSpeeds, render }
})()
