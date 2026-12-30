'use strict'

// Browsing holds only the current window's opaque record tokens. Opening the
// timeline or returning from a saved view keeps the last query and position.
const recordBrowser = (() => {
  const sources = {
    analysis: '分析',
    replay: '回放',
    monitor: '目录监测',
    capture: '离线接收',
    instrument: '工作站',
  }
  const empty = () => ({ query: '', method: '', status: '', source: '', offset: 0 })
  let folder = null,
    current = 'home',
    pending = false
  const filters = { home: empty(), directory: empty() }
  let lastImport = null
  const stamp = (item) =>
    item.started
      ? item.started.slice(0, 19).replace('T', ' ')
      : item.archiveOriginal
        ? stampText(item.archiveOriginal)
        : item.we1
          ? ''
          : stampText(item.file)
  const stage = (item) => item.finish === '阶段快照（采集未结束）'
  function deviceQuality(item) {
    if (item.source !== 'instrument') return ''
    if (stage(item)) return '采集阶段快照，不代表仪器已停止'
    const device = item.integrity?.device
    if (!device)
      return [
        item.exitSent === true ? '退出指令已发送' : '退出未确认',
        item.closed === true ? '端口已关闭' : '端口关闭未确认',
      ].join(' · ')
    return [
      { sent: '退出指令已发送', unconfirmed: '退出未确认', unknown: '未记录退出指令' }[device.exit],
      { closed: '端口已关闭', unconfirmed: '端口关闭未确认', unknown: '未记录端口关闭' }[device.port],
    ]
      .filter(Boolean)
      .join(' · ')
  }
  function warning(item) {
    if (item.source !== 'instrument' || stage(item)) return ''
    const device = item.integrity?.device
    if (!device)
      return [item.exitSent !== true ? '退出未确认' : '', item.closed !== true ? '端口关闭未确认' : '']
        .filter(Boolean)
        .join(' · ')
    return [
      device.exit === 'unknown' ? '未记录退出指令' : device.exit !== 'sent' ? '退出未确认' : '',
      device.port === 'unknown' ? '未记录端口关闭' : device.port !== 'closed' ? '端口关闭未确认' : '',
    ]
      .filter(Boolean)
      .join(' · ')
  }

  function dataQuality(item) {
    const q = item.integrity
    if (!q) return ''
    const notices = []
    if (q.storage === 'invalid') notices.push('记录块或清单不一致')
    if (q.metadata === 'conflict') notices.push('点数与元数据不一致')
    const planned = q.channels.some((channel) => Number.isSafeInteger(channel.planned))
    const sizes = {
      matched: q.storage === 'prefix' ? '存储范围达到计划（待回读）' : '点数符合计划',
      short: '点数不足计划',
      excess: '点数超出计划',
      mixed: '各路点数与计划不符',
      variable: '变长记录 · 无固定计划点数',
      unknown: planned ? '部分计划点数未记录或无法核对' : '计划点数未记录',
    }
    if (sizes[q.plan] && !(q.storage === 'invalid' && q.plan === 'matched')) notices.push(sizes[q.plan])
    return notices.join(' · ')
  }

  function pointCount(item) {
    const channelPoints = (recorded, planned) => {
      if (!Number.isSafeInteger(recorded)) return '无法核对点数'
      const n = recorded.toLocaleString()
      return Number.isSafeInteger(planned) ? n + ' / ' + planned.toLocaleString() + ' 点' : n + ' 点'
    }
    const q = item.integrity
    const extent = q?.storage === 'prefix' ? '（存储范围）' : ''
    if (
      q &&
      q.channels.length > 1 &&
      (q.independent ||
        !Number.isSafeInteger(item.points) ||
        q.channels.some((c) => c.recorded !== item.points || c.planned !== item.expected))
    ) {
      return (
        q.channels
          .map(
            (c, i) => (c.label || '第 ' + (i + 1) + ' 路') + ' ' + channelPoints(c.recorded, c.planned),
          )
          .join('；') + extent
      )
    }
    if (!Number.isSafeInteger(item.points)) return q ? '无法核对点数' : ''
    return channelPoints(item.points, item.expected) + extent
  }

  function badgeText(item) {
    return [recordState(item), dataQuality(item), item.temporaryRecovery ? '临时恢复' : '']
      .filter(Boolean)
      .join(' · ')
  }

  function dataProblem(item) {
    const q = item.integrity
    return (
      !!q &&
      (q.storage === 'invalid' ||
        q.metadata === 'conflict' ||
        (item.state === 'complete' && ['short', 'excess', 'mixed'].includes(q.plan)))
    )
  }
  function statusOf(item) {
    if (item.state === 'unavailable') return '无法读取'
    if (item.state === 'complete' && (warning(item) || dataProblem(item))) return '待核对'
    if (item.state === 'complete' && item.source === 'analysis') return '已保存'
    return recordState(item)
  }

  async function open(action = current, children = folder?.children || false) {
    if (pending) return
    pending = true
    const currentPane = $('recordPane')
    const original = currentPane?.isConnected && $('box').open ? currentPane : null
    if (original) original.setAttribute('aria-busy', 'true')
    try {
      let list
      if (action === 'home') list = await api('recordings')
      else {
        const selected = await api(action === 'choose' ? 'chooseRecordFolder' : 'readRecordFolder', {
          children,
        })
        if (!selected) return
        if (action === 'choose') filters.directory = empty()
        folder = { directory: selected.directory, children: selected.children }
        list = selected.records
      }
      if (original && (!original.isConnected || !$('box').open)) return
      current = action === 'home' ? 'home' : 'directory'
      render(list)
    } catch (error) {
      // If the directory was removed, home and the native picker stay available.
      if (!original && action === 'directory') {
        current = 'home'
        render(await api('recordings'))
      }
      throw error
    } finally {
      pending = false
      if (original) original.removeAttribute('aria-busy')
    }
  }

  function importButton() {
    const button = btn('导入 WE1 记录…', async () => {
      if (pending) return
      const pane = $('recordPane')
      pending = true
      pane.setAttribute('aria-busy', 'true')
      button.disabled = true
      try {
        const report = await api('importWe1Records')
        if (!report) return
        lastImport = report
        if (pane.isConnected && $('box').open) showImport()
      } finally {
        button.disabled = false
        pane.removeAttribute('aria-busy')
        pending = false
      }
    })
    button.id = 'importWe1'
    button.title = '选择一份或多份 JSON、JSONL、NDJSON，按原码复算后保存到本机历史'
    return button
  }

  function showImport() {
    const pane = el('div', '')
    pane.id = 'recordPane'
    const counts = { imported: 0, existing: 0, review: 0 }
    const names = { imported: '新导入', existing: '已有', review: '需核对' }
    const totals = el('div', '')
    totals.className = 'recordTotals'
    const rows = el('div', '')
    rows.className = 'historyList we1List'
    for (const row of lastImport) {
      counts[row.status]++
      const node = el('div', '')
      node.dataset.result = row.status
      const detail = el('div', '')
      const file = row.file + (row.line ? ' · 第 ' + row.line + ' 行' : '')
      const direction = row.reverse ? '反向' : '正向'
      const method = row.method
        ? row.method + ' · ' + direction + (row.segments ? ' · ' + row.segments + ' 段' : '')
        : ''
      const points = row.monitor_points
        ? '溶出 ' + row.points + ' 点，沉积 ' + row.monitor_points + ' 点'
        : row.points + ' 点'
      const summary = row.record
        ? [method, points, row.legacy ? '旧版记录' : '']
        : [method, row.reason, row.device_error]
      detail.append(el('strong', file), el('small', summary.filter(Boolean).join('　')))
      node.append(el('span', names[row.status]), detail)
      if (row.record)
        node.append(btn('打开分析', () => restoreRecord(historyRef(row.record), row.record)))
      rows.append(node)
    }
    const count = el(
      'span',
      Object.keys(counts)
        .map((key) => names[key] + ' ' + counts[key])
        .join('　'),
    )
    count.id = 'we1Totals'
    totals.append(count)
    if (counts.review) {
      const check = el('input', '')
      check.type = 'checkbox'
      check.id = 'we1Review'
      check.onchange = () => {
        for (const entry of rows.children)
          entry.hidden = check.checked && entry.dataset.result !== 'review'
        rows.scrollTop = 0
      }
      const only = el('label', '')
      only.append(check, el('span', '只看需核对'))
      totals.append(only)
    }
    const foot = el('div', '')
    foot.className = 'recordLinks'
    const back = btn('返回本机历史', () => {
      filters.home = empty()
      return open('home')
    })
    back.id = 'we1Home'
    const save = btn('导出核查报告…', async () => text('feedback', await api('exportWe1ImportReport')))
    save.id = 'we1Report'
    foot.append(back, importButton(), save)
    pane.append(
      totals,
      rows,
      el('small', '核查通过的记录已存入本机历史。需核对的记录保留原文件，未写入历史。'),
      foot,
    )
    dialog('WE1 外接模拟电解池 · 导入结果', [pane])
  }

  function render(list) {
    const state = filters[current]
    const external = current === 'directory'
    const pane = el('div', '')
    pane.id = 'recordPane'
    const locations = el('div', '')
    locations.className = 'historyLocations'
    for (const [key, title] of [
      ['home', '本机历史'],
      ...(folder ? [['directory', folder.directory]] : []),
    ]) {
      const node = btn(title, () => open(key))
      node.id = key === 'home' ? 'recordsHome' : 'recordsFolder'
      node.title = title
      node.setAttribute('aria-pressed', String(current === key))
      locations.append(node)
    }
    const tools = el('div', '')
    tools.className = 'recordBrowseTools'
    if (external) {
      const check = el('input', '')
      check.type = 'checkbox'
      check.id = 'recordsChildren'
      check.checked = folder.children
      check.onchange = () =>
        guard(async () => {
          const next = check.checked
          check.checked = folder.children
          await open('directory', next)
        })
      const label = el('label', '')
      label.append(check, el('span', '包含一级子目录'))
      tools.append(label)
    }
    const choose = btn('选择记录目录…', () => open('choose', false))
    choose.id = 'pickRecordsFolder'
    const refresh = btn('刷新', () => open())
    refresh.id = 'refreshRecords'
    tools.append(choose, refresh)
    locations.append(tools)
    const search = el('input', '')
    search.type = 'search'
    search.id = 'historyQuery'
    search.placeholder = '搜索名称、日期、目录或文件名'
    search.setAttribute('aria-label', '搜索记录')
    search.value = state.query

    const methodNames = Object.fromEntries(
      Object.entries(methods).map(([key, data]) => [code(key), data[0]]),
    )
    const byMethod = [...new Set(list.map((i) => i.technique).filter(Boolean))].sort()
    const bySource = [...new Set(list.map((i) => i.source).filter(Boolean))]
    const statuses = list.map(statusOf)
    const byStatus = [...new Set(statuses)]
    if (list.some(warning)) byStatus.push('退出待核对')
    const toolbar = el('div', '')
    toolbar.className = 'recordQuery'
    toolbar.append(search)
    function filter(id, key, all, pairs) {
      const control = select([['', all], ...pairs])
      control.id = id
      control.setAttribute('aria-label', all)
      if (!pairs.some(([value]) => value === state[key])) state[key] = ''
      control.value = state[key]
      control.onchange = () => {
        state[key] = control.value
        update(true)
      }
      toolbar.append(control)
    }
    function countText(name, values, key) {
      const n = values.filter((value) => value === key).length
      return name + ' (' + n + ')'
    }
    filter(
      'recordMethod',
      'method',
      '全部方法',
      byMethod.map((key) => [key, key + (methodNames[key] ? '　' + methodNames[key] : '')]),
    )
    filter(
      'recordSource',
      'source',
      '全部来源',
      bySource.map((key) => [key, sources[key] || key]),
    )
    filter(
      'recordStatus',
      'status',
      '全部状态',
      byStatus.map((key) => [
        key,
        key === '退出待核对'
          ? key + ' (' + list.filter(warning).length + ')'
          : countText(key, statuses, key),
      ]),
    )
    const label = el('div', '')
    label.className = 'recordTotals'
    const info = el('span', '')
    info.id = 'recordCount'
    info.setAttribute('aria-live', 'polite')
    const reset = btn('清空筛选', () => {
      filters[current] = empty()
      render(list)
    })
    label.append(info, reset)
    const rows = el('div', '')
    rows.className = 'historyList'
    rows.onscroll = () => {
      state.offset = rows.scrollTop
    }
    const entries = list.map((item) => {
      const node = el('div', '')
      const title = [item.subfolder, item.file].filter(Boolean).join(' / ')
      const status = statusOf(item)
      const note = warning(item)
      if (item.state === 'unavailable') {
        node.className = 'recordBroken'
        node.append(el('strong', title), el('span', status))
      } else {
        const openRecord = btn('', () => restoreRecord(historyRef(item), item))
        openRecord.className = 'record'
        openRecord.title = title
        const device = item.source === 'instrument' && item.technique
        const method = [item.technique, methodNames[item.technique]].filter(Boolean).join('　')
        const titleParts =
          device && item.we1
            ? [item.first, item.we1]
            : device
              ? [item.sample, method]
              : [item.sample, item.plan, item.first]
        const name = item.archiveOriginal
          ? item.file
          : [...new Set(titleParts.filter(Boolean))].join(' · ') || item.file
        const lead = el('div', '')
        lead.className = 'recordLine'
        const badge = el('span', badgeText(item))
        if (note || dataProblem(item) || status === '异常中断' || status === '未完成')
          badge.className = 'recordWarning'
        lead.append(el('strong', name), badge)
        if (item.opened && !item.inFolder) node.classList.add('openedRecord')
        const origin = item.we1
          ? '外接 WE1 模拟电解池'
          : item.internal
            ? '内置电阻'
            : ['OCPT', 'ECN'].includes(item.technique) && device
              ? '空载检查'
              : sources[item.source] || '记录'
        const parts = [
          stamp(item),
          item.archiveOriginal ? '已归档' : '',
          device ? '' : item.technique,
          origin,
          item.conditions,
          item.count > 1 ? item.count + ' 路' : '',
          item.mode && item.mode !== 'raw' ? modeName(item.mode) : '',
          item.subfolder,
        ]
        const details = el('small', parts.filter(Boolean).join('　'))
        details.title = details.textContent
        const evidence = el('small', [pointCount(item), deviceQuality(item)].filter(Boolean).join('　'))
        evidence.className = 'recordEvidence'
        openRecord.append(lead, details)
        if (evidence.textContent) openRecord.append(evidence)
        node.append(openRecord)
        if (item.changes) {
          const changes = item.changes - item.marks
          const text = [item.marks ? '标记 ' + item.marks : '', changes ? '变更 ' + changes : '']
            .filter(Boolean)
            .join(' · ')
          const events = btn(text, () => timelineView(item))
          events.className = 'eventLink'
          node.append(events)
        }
        node.append(saveWholeRecord(item))
      }
      rows.append(node)
      const contents = [
        node.textContent,
        title,
        item.archiveOriginal,
        item.first,
        item.plan,
        methodNames[item.technique],
        item.technique,
        item.source,
        sources[item.source],
      ]
        .join(' ')
        .toLowerCase()
      return { node, item, status, contents }
    })
    const note = el('p', '')
    note.className = 'recordEmpty'
    function update(clearPosition = false) {
      const terms = state.query.toLowerCase().trim().split(/\s+/)
      const methods = new Set()
      let n = 0,
        marks = 0
      for (const { node, item, status, contents } of entries) {
        node.hidden = !!(
          (state.method && item.technique !== state.method) ||
          (state.source && item.source !== state.source) ||
          (state.status === '退出待核对' ? !warning(item) : state.status && status !== state.status) ||
          !terms.every((t) => contents.includes(t))
        )
        if (!node.hidden) {
          n++
          marks += item.marks || 0
          if (item.technique) methods.add(item.technique)
        }
      }
      reset.hidden = !(state.method || state.source || state.status || state.query)
      info.textContent = [
        n + (n < list.length ? ' / ' + list.length : '') + ' 份记录',
        methods.size ? methods.size + ' 种方法' : '',
        marks ? marks + ' 处标记' : '',
      ]
        .filter(Boolean)
        .join('　')
      note.textContent = !list.length
        ? external
          ? '当前范围内没有 VLT 记录。可勾选包含一级子目录或选择其他目录。'
          : '这里会保留保存的分析、试读和工作站记录。'
        : '没有符合条件的记录，请调整筛选或搜索内容。'
      note.hidden = n > 0
      rows.hidden = !n
      if (clearPosition) rows.scrollTop = state.offset = 0
    }
    search.oninput = () => {
      state.query = search.value
      update(true)
    }
    update()
    const foot = el('div', '')
    foot.className = 'recordLinks'
    foot.append(btn('按实验序列查看', batches.history))
    if (lastImport) {
      const report = btn('上次导入结果', showImport)
      report.id = 'lastWe1'
      foot.append(report)
    }
    foot.append(
      importButton(),
      btn('打开单份 VLT…', () => restoreRecord()),
    )
    pane.append(locations, toolbar, label, rows, note, foot)
    dialog('历史记录', [pane])
    search.focus({ preventScroll: true })
    search.setSelectionRange(search.value.length, search.value.length)
    rows.scrollTop = state.offset
  }
  return { open, warning, stamp, statusOf, pointCount, dataQuality, deviceQuality, badgeText }
})()

let openingHistory = false
async function historyList() {
  if (!playing) return recordBrowser.open()
  if (openingHistory) return
  openingHistory = true
  try {
    await api('projectHistory')
    status('已打开独立历史分析窗口，当前记录保持原状态')
  } finally {
    openingHistory = false
  }
}
