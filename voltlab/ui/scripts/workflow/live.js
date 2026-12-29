'use strict'
let livePending = false,
  liveIssue = '',
  livePointCount = 0,
  liveShown = { points: -1, revision: -1 }
function freeze(on) {
  playing = on
  projectMenu.check()
  for (const id of [
    'set',
    'library',
    'lower',
    'wave',
    'curve',
    'open',
    'watch',
    'load',
    'save',
    'archive',
    'more',
    'quant',
    'circuits',
    'cvSim',
    'ports',
    'speed',
    'demo',
  ])
    $(id).inert = on
  for (const id of ['png', 'svg', 'pdf', 'xlsx', 'vlt']) $(id).disabled = on
  $('snapshot').disabled = false
  text('snapshot', on ? '标记当前时刻' : '保存分析到历史记录')
  $('limit').disabled = on
  $('finish').hidden = !on
  $('speed').hidden = on && signalInput.active
  const hardware = on && signalInput.device
  text('finish', hardware ? '停止采集' : on && signalInput.active ? '结束接收' : '结束回放')
  $('finish').classList.toggle('stopUSB', hardware)
  $('play').hidden = hardware
  $('ports').classList.toggle('isReading', hardware)
  if (on) {
    $('play').disabled = false
    $('live').title = ''
    $('snapshot').disabled = signalInput.active
    if (signalInput.active) {
      $('limit').value = 1
      text('pct', '0%')
    }
  }
  $('play').textContent = on ? 'Ⅱ　暂停' : '▶　回放'
  livePending = false
  liveIssue = ''
  if (!on) {
    clearTimeout(timer)
    $('limit').value = 100
    text('pct', '100%')
  }
}
function configureLive(delay) {
  const id = ++revision
  clearTimeout(timer)
  livePending = true
  liveIssue = ''
  $('snapshot').disabled = true
  timer = setTimeout(async () => {
    if (!playing || id !== revision) return
    try {
      const p = payload()
      const state = await api('configureLive', p)
      if (!playing || id !== revision) return
      liveShown = { points: -1, revision: -1 }
      if (signalInput.internal) text('shift', '内置电阻 · 不换算 RHE')
      else if (p.o.basis === 'original') text('shift', '原始电位 · 不换算 RHE')
      else if (state.shift != null)
        text('shift', p.o.basis === 'raw' ? 'RHE = E参比 ' + signed(+state.shift) + ' V' : '数据已是 RHE')
      $('snapshot').disabled = false
      status('分析条件已更新 · 原始记录继续写入')
    } catch (e) {
      if (id === revision && playing) {
        liveIssue = e.message
        issue(e)
        text('measureNote', e.message)
        text('readout', '输入尚未生效，保留上次有效图形')
      }
    } finally {
      if (id === revision) livePending = false
    }
  }, delay)
}
async function poll(token) {
  liveShown = { points: -1, revision: -1 }
  try {
    while (playing && token === serial) {
      const id = revision
      const info = await api('poll', liveShown)
      if (!playing || token !== serial) return
      if (info.capture && info.state !== 'running') {
        if (trialQueue.active) return await trialQueue.finish(info)
        return signalInput.finish(info)
      }
      if (info.error) throw Error(info.error)
      if (info.capture) signalInput.syncChannel(info)
      if (
        id === revision &&
        !livePending &&
        !liveIssue &&
        $('selection').hidden &&
        !hand.busy() &&
        !plotNav.dragging()
      ) {
        if (info.frame) display(info.frame)
        if (info.waiting) {
          clearMetrics()
          text('readout', '显示原始数据，等待满足分析条件')
          text('notes', info.waiting)
          if (info.raw) {
            axes = info.raw.at(-1)
            renderChecks(axes.checks)
            image(info.raw[0])
            text('plotName', '原始数据')
          }
        }
        liveShown = { points: info.points, revision: info.revision }
      }
      livePointCount = info.points
      const pct = Math.floor((info.points / info.total) * 100)
      $('limit').value = Math.max(1, pct)
      text('pct', pct + '%')
      if (info.capture) signalInput.progress(info)
      else {
        text('source', (paused ? '已暂停' : '文件回放') + ' · ' + info.points.toLocaleString() + ' 点')
        text(
          'live',
          '已存 ' +
            info.points.toLocaleString() +
            ' / ' +
            info.total.toLocaleString() +
            ' 点 · ' +
            info.saved +
            ' 次修改或标记',
        )
      }
      if (info.state !== 'running') {
        if (batches.active) return await batches.finish()
        freeze(false)
        schedule(0)
        text('live', '回放已存档 · 未连接仪器')
        if (!info.error) appendRecordCopy(info.record)
        status('已保存原始点和分析变更，可在历史记录中按时间查看')
        return
      }
      await new Promise((r) => setTimeout(r, 135))
    }
  } catch (e) {
    if (token === serial) {
      if (batches.active) {
        await batches.finish(true).catch(() => {})
        issue(e)
        return
      }
      const stopped = await api('end', null).catch(() => null)
      if (signalInput.active) {
        if (trialQueue.active) await trialQueue.finish(stopped, true)
        else signalInput.finish(stopped)
        issue(e)
        return
      }
      freeze(false)
      schedule(0)
      issue(e)
      text('live', '回放异常，检查历史记录')
    }
  }
}
async function play() {
  if (playing) {
    await api('pause', !paused)
    paused = !paused
    text('play', paused ? '▶　继续' : 'Ⅱ　暂停')
    return
  }
  const p = payload()
  if (!p.ids.length || view !== 'curve') throw Error('请先选择曲线')
  await stop()
  $('play').disabled = true
  try {
    const name = await api('begin', { ...p, seconds: +$('speed').value })
    startPlayback(name)
  } finally {
    $('play').disabled = false
  }
}
function startPlayback(name) {
  clearTimeout(timer)
  revision++
  paused = false
  livePointCount = 0
  freeze(true)
  if (signalInput.active) {
    status(signalInput.device ? 'USB 采集 · 电极夹保持断开' : '离线分块接收 · 完整采样点自动保存')
    text('hint', signalInput.device ? '空载检查 · 原始电位和主机到达时间同时保存。图中 RHE 仅用于核对换算。' : '接收时可调整分析和标记时刻。暂停只影响文件读取。')
    if (signalInput.noise) {
      status('ECN 电流输入检查 · 电极夹保持断开')
      text('hint', '显示断夹输入的电流统计。逐点保存原码和到达时间，不代表真实样品。')
    }
    if (signalInput.internal) {
      status('内置电阻检查 · 电极夹保持断开')
      text('hint', '测试按设定电位显示，原码与到达时间逐点保存。')
    }
    text('source', '等待首批完整采样点')
    text('empty', '等待首批完整采样点…')
    text('live', signalInput.device ? '正在核对固件与标定' : '离线接收 · 未连接仪器')
  } else {
    status('按文件点数等比例回放 · ' + name)
    text('hint', '可在回放中修改分析或标记时刻。原始数据独立保存。')
  }
  $('plot').removeAttribute('src')
  text('notes', '')
  text('readout', '')
  clearMetrics()
  poll(++serial)
}
async function finishReplay() {
  if (batches.active) return batches.finish(true)

  ++serial
  clearTimeout(timer)
  if (signalInput.active) {
    if (signalInput.device || trialQueue.active) {
      text('finish', '正在停止…')
      $('finish').disabled = true
    }
    try {
      const target = signalInput.device ? { record: signalInput.record } : null
      const stopped = await api('end', target)
      if (trialQueue.active) return await trialQueue.finish(stopped, true)
      return signalInput.finish(stopped)
    } finally {
      $('finish').disabled = false
    }
  }
  const info = await api('end').finally(() => freeze(false))
  if (info.error) throw Error(info.error)
  if (info.state === 'complete') {
    schedule(0)
    return
  }
  await restoreRecord(info.record)
  text('live', '已结束 · 保留 ' + info.points.toLocaleString() + ' 个已保存点')
  appendRecordCopy(info.record)
  status('当前显示中止时的数据，原文件仍在左侧列表')
}
function pinLive() {
  if (signalInput.device) {
    return guard(async () => {
      const mark = await api('pin', { note: signalInput.internal ? '内置电阻检查标记' : signalInput.noise ? '断夹电流标记' : '空载采集标记' })
      status('已保存标记 ' + mark + ' · 采集继续，可从历史记录回到该点')
    })
  }
  const field = el('input', '')
  field.id = 'pinName'
  field.maxLength = 240
  field.placeholder = '例如 还原峰出现'
  const resume = !paused
  return guard(async () => {
    if (resume) await play()
    if (!playing) return
    const token = serial
    let left = false
    const leave = () => {
      if (left || $('box').open) return
      left = true
      $('box').removeEventListener('close', leave)
      if (resume && playing && token === serial && paused) return guard(play)
    }
    const save = btn('保存标记', async () => {
      save.disabled = true
      try {
        await api('pin', { note: field.value.trim() })
        if (!field.isConnected) return
        $('box').close()
        // WebView2 may defer a dialog's close event when the window is hidden.
        await leave()
        status('已标记当前数据和分析条件，可从历史记录恢复')
      } finally {
        save.disabled = false
      }
    })
    save.className = 'primary'
    dialog('标记当前时刻', [
      el(
        'p',
        signalInput.active
          ? '读取暂停。保存当前已存点的位置和分析设置。'
          : '回放暂停，保留当前位置和当前分析设置。关闭后恢复原来的播放状态。',
      ),
      line('说明', field),
      save,
    ])
    field.onkeydown = (e) => {
      if (e.key === 'Enter') save.click()
    }
    field.focus()
    $('box').addEventListener('close', leave)
  })
}

const modeName = (m) =>
  ({
    raw: '原始曲线',
    manual: '手动画线',
    window: '区间测量',
    cap: 'Cdl / ECSA',
    tafel: 'Tafel',
    special: '特征图',
    corrosion: '腐蚀分析',
    cvmodel: 'CV 模型',
    autopeak: '自动寻峰',
    transform: '数据变换',
    eis: '阻抗拟合',
    ssfSweep: '扫描分段',
    ssfHold: '阶跃分段',
    chargeTime: '累积电量',
    netCharge: '扣背景电量',
    pulseCharge: '积分窗核对',
    pulsePairs: '两组差值',
    currentRatio: '电流比',
    fourier: '谐波与频谱',
    bode: 'Bode 幅值',
    phase: 'Bode 相位',
  })[m] || m
function stampText(name) {
  return name.replace(/^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2}).*/, '$1-$2-$3  $4:$5:$6')
}
function presentRecord(all, ids, o) {
  if (view !== 'curve') switchView('curve')
  plotNav.restore()
  hand.restore()
  associate(o.conditionsFrom, ids)
  $('options').reset()
  $('styleForm').reset()
  formSet($('options'), o)
  formSet($('styleForm'), o.paper || {})
  if (!o.currentSign && +o.r) $('options').elements.currentSign.value = 'anodic'
  if (all[ids[0]]?.[5] !== 'internal') {
    if (o.ref) for (const k of ['kind', 'offset', 'temp', 'ph']) $(k).value = o.ref[k] ?? ''
    $('area').value = o.area ?? ''
  }
  assignRecipe(ids, o.recipe)
  if (o.quant) quant.restore(o.quant)
  if (o.circuit) circuits.restore(o.circuit)
  if (o.cvmodel) cvSim.restore(o.cvmodel)
  reflayout()
  mode(o.mode || 'raw')
  chartNotes.restore(o.paper?.annotations)
  drawFiles(all, ids, [], true)
  panel(false)
}
function historyRef(item) {
  return { file: item.file, ...(item.opened ? { opened: item.opened } : {}) }
}
function recordState(item) {
  if (item.state === 'complete') return '已收齐'
  if (item.state === 'stopped' && item.finish === '手动停止') return '手动停止'
  if (item.finish === '异常中断') return '异常中断'
  return '未完成'
}
async function restoreRecord(config = null, item = null) {
  await stop()
  const data = await api(config ? 'restore' : 'importRecord', config)
  if (!data) return
  if (data.record) showVlt(data.record, data.item)
  else showVlt(data, item)
}
function showVlt(data, item) {
  if (data.single) {
    const pane = el('div', '')
    pane.className = 'benchSingle'
    pane.append(el('strong', data.title), el('p', '只收到一个采样点，保留读数，不绘制曲线。'))
    for (const [label, value] of data.single) pane.append(line(label, el('output', String(value))))
    pane.append(el('p', data.closed ? '退出序列已发送，端口已关闭。' : '未确认退出，请核实仪器状态。'))
    if (data.warning) pane.append(el('p', data.warning))
    if (item) pane.append(saveWholeRecord(item))
    pane.append(btn('返回历史记录', historyList))
    dialog('USB 单点读数', [pane])
    return
  }
  const [[all, ids], o, state] = data
  if ($('box').open) $('box').close()
  presentRecord(all, ids, o)
  const count = all[ids[0]]?.[2]
  const summary = state === 'bookmark' ? '已恢复至标记点 ·'
    : state === 'complete' ? '已恢复记录'
    : item ? recordState(item) + ' · 已恢复' : '记录未完成 · 仅加载已保存点'
  text('live', summary + (count ? ' ' + count.toLocaleString() + ' 点' : ''))
  if (item?.changes) {
    const marks = btn(item.marks ? '查看 ' + item.marks + ' 个标记' : '查看分析变更', () => timelineView(item))
    marks.className = 'recordShortcut'
    marks.title = item.file
    $('live').append(marks)
  }
}
function appendRecordCopy(file) {
  if (!file) return
  const button = saveWholeRecord({ file })
  button.classList.add('recordShortcut')
  button.title = '另存 ' + file + ' 的全部通道和标记'
  $('live').append(button)
}
function saveWholeRecord(item) {
  const save = btn('另存整份记录', async () => {
    save.disabled = true
    try {
      const saved = await api('copyRecord', historyRef(item))
      if (!saved) return
      const desc = [recordState(saved), saved.count + ' 条曲线', saved.marks + ' 个标记',
        saved.changes > saved.marks ? saved.changes - saved.marks + ' 次变更' : ''].filter(Boolean)
      const message = el('p', saved.path)
      message.className = 'recordLocation'
      dialog('已另存整份记录', [el('strong', desc.join(' · ')), message,
        btn('返回历史记录', historyList), btn('完成', () => $('box').close())])
    } finally {
      save.disabled = false
    }
  })
  save.className = 'recordCopy'
  save.title = '另存所有已写入的数据、通道、标记和分析变更。保持原有完成状态。'
  return save
}
async function timelineView(item) {
  const table = el('div', '')
  table.className = 'recordEvents'
  const changes = await api('timeline', historyRef(item))
  for (const change of changes) {
    const row = el('div', '')
    const detail = el('div', '')
    detail.append(
      el(
        'strong',
        change.note || (!change.seq ? '开始记录' : '调整分析') + ' · ' + modeName(change.mode),
      ),
      el(
        'small',
        change.stamp.slice(11, 19) +
          '　' +
          change.points.toLocaleString() +
          ' 点　' +
          (change.channel ? change.channel + '　' : '') +
          change.steps +
          ' 个处理步骤',
      ),
    )
    const params = { ...historyRef(item), revision: change.seq }
    row.append(detail)
    if (change.available) row.append(btn('回到此时', () => restoreRecord({ ...params, cut: true }, item)))
    row.append(btn('应用到整条记录', () => restoreRecord(params, item)))
    table.append(row)
  }
  const box = el('div', '')
  box.id = 'eventPane'
  box.append(el('p', item.first + '　' + stampText(item.file)), table,
    btn('查看整份记录', () => restoreRecord(historyRef(item), item)), saveWholeRecord(item),
    btn('返回历史记录', historyList))
  dialog('标记和分析变更', [box])
}
async function historyList() {
  const list = await api('recordings')
  const outer = el('div', ''),
    search = el('input', ''),
    records = el('div', '')
  outer.id = 'recordPane'
  records.className = 'historyList'
  search.type = 'search'
  search.placeholder = '按日期、文件、方案或方法查找'
  search.id = 'historyQuery'
  for (const item of list) {
    const name = item.file
    if (item.state === 'unavailable') {
      records.append(el('p', name + ' · 无法读取记录'))
      continue
    }
    const stamp = stampText(name)
    const label = [item.sample, item.plan, item.first, item.count > 1 ? item.count + ' 条' : '']
      .filter(Boolean)
      .join(' · ')
    const row = el('div', '')
    const button = btn('', () => restoreRecord(historyRef(item), item))
    button.title = name
    if (item.opened) row.classList.add('openedRecord')
    const state = item.state === 'complete' ? '' : ' · ' + recordState(item)
    const source =
      { analysis: '分析', replay: '回放', monitor: '目录监测', capture: '离线接收', instrument: '工作站检查' }[item.source] ||
      '记录'
    const desc = [item.opened ? '本窗口打开' : '', stamp, source + state,
      item.points ? item.points.toLocaleString() + ' 点' : '', item.technique, modeName(item.mode)].filter(Boolean).join('　')
    button.className = 'record'
    button.append(el('strong', label), el('small', desc))
    row.append(button)
    if (item.changes) {
      const more = btn(
        item.marks
          ? '标记 ' + item.marks + ' · 变更 ' + (item.changes - item.marks)
          : '查看 ' + item.changes + ' 次变更',
        () => timelineView(item),
      )
      more.className = 'eventLink'
      row.append(more)
    }
    row.append(saveWholeRecord(item))
    records.append(row)
  }
  const note = el('p', '')
  const update = () => {
    let visible = 0
    for (const row of records.children) {
      const filename = row.querySelector('.record')?.title || ''
      row.hidden = !(row.textContent + ' ' + filename).toLowerCase().includes(search.value.trim().toLowerCase())
      if (!row.hidden) visible++
    }
    note.textContent = !list.length
      ? '还没有记录。保存分析或回放文件后可在此查看。'
      : visible
        ? ''
        : '找不到符合条件的记录'
    note.hidden = !note.textContent
  }
  search.oninput = update
  update()
  outer.append(
    search,
    records,
    note,
    btn('按实验序列查看', batches.history),
    btn('打开其他位置的 VLT 记录', () => restoreRecord()),
  )
  dialog('历史记录', [outer])
}
