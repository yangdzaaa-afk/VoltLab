'use strict'
const conditionsLabel = (zh, en) => typeof planLabel === 'function' ? planLabel(zh, en) : zh

async function showConditions() {
  if (playing || !files.length) return
  const selected = checked()
  const all = files.map((_, i) => i)
  const visible = all.filter((i) => !$('files').children[i].hidden)
  const choices = []
  if (selected.length) choices.push(['checked', conditionsLabel('已勾选 · ' + selected.length + ' 条', 'Checked · ' + selected.length + ' curves')])
  if (visible.length && visible.length < all.length)
    choices.push(['visible', conditionsLabel('搜索结果 · ' + visible.length + ' 条', 'Search results · ' + visible.length + ' curves')])
  choices.push(['all', conditionsLabel('全部数据 · ' + all.length + ' 条', 'All data · ' + all.length + ' curves')])
  const groups = { checked: selected, visible, all }
  const scope = select(choices)
  if (selected.length < 2)
    scope.value = visible.length > 1 && visible.length < all.length ? 'visible' : 'all'
  scope.id = 'conditionsScope'
  scope.title = conditionsLabel('选择对照范围', 'Comparison scope')
  const pane = el('section', '')
  pane.id = 'conditionReview'
  const bar = el('div', '')
  bar.className = 'gridTools'
  const tabs = el('span', '')
  const search = el('input', '')
  search.type = 'search'
  search.placeholder = conditionsLabel('查找条件或数值', 'Find conditions or values')
  search.id = 'conditionsQuery'
  const exportButton = btn(conditionsLabel('导出全部 Excel', 'Export all to Excel'), async () => {
    exportButton.disabled = true
    try {
      text('feedback', await api('conditionsExcel', { ids: order }))
    } finally {
      exportButton.disabled = false
    }
  })
  exportButton.id = 'conditionsExcel'
  exportButton.title = conditionsLabel('导出所选范围的条件差异、全部条件与文件来源，保留当前对照列', 'Export differences, all conditions and file sources for the selected scope, retaining the comparison column')
  const summary = el('div', '')
  summary.className = 'conditionsSummary'
  const box = el('div', '')
  box.id = 'conditionsTable'
  const note = el(
    'p',
    conditionsLabel('只比较原始记录。橙色标出与首列不同或缺失的值。工作区的参比、pH、温度和面积不会补入此表。', 'Compare original records only. Orange marks differences from the first column or missing values. Workspace reference, pH, temperature and area are not added to this table.'),
  )
  const filler = el('span', '')
  filler.className = 'spacer'
  bar.append(tabs, filler, scope, search, exportButton)
  pane.append(bar, summary, box, note)
  let order = [],
    data = null,
    tab = 'all',
    version = 0
  const filters = [
    ['all', conditionsLabel('采集条件', 'Acquisition conditions')],
    ['changed', conditionsLabel('只看差异', 'Differences only')],
    ['source', conditionsLabel('文件来源', 'File source')],
  ]
  for (const [key, label] of filters) {
    const b = btn(label, () => {
      tab = key
      draw()
    })
    b.dataset.mode = key
    tabs.append(b)
  }
  function short(v) {
    if (v === null) return conditionsLabel('未记录', 'Not recorded')
    if (v === '') return conditionsLabel('空文本', 'Empty text')
    if (typeof v === 'number' && v !== 0 && (Math.abs(v) < 0.001 || Math.abs(v) >= 1e8))
      return v.toExponential()
    if (typeof v === 'boolean') return v ? conditionsLabel('是', 'Yes') : conditionsLabel('否', 'No')
    return String(v)
  }
  function draw() {
    if (!data) return
    for (const b of tabs.children) b.classList.toggle('chosen', b.dataset.mode === tab)
    const conditions = data.rows.filter((r) => r.group !== 'source')
    const changed = conditions.filter((r) => r.changed)
    const source = data.rows.filter((r) => r.group === 'source')
    const terms = search.value.trim().toLowerCase().split(/\s+/)
    const fields =
      tab === 'source'
        ? source
        : tab === 'changed'
          ? changed
          : [...changed, ...conditions.filter((r) => !r.changed)]
    const matches = fields.filter((row) => {
      const text = [row.field, ...row.values.map(short), ...row.values.map(v => v === null ? '未记录 Not recorded' : v === '' ? '空文本 Empty text' : typeof v === 'boolean' ? (v ? '是 Yes' : '否 No') : '')].join(' ').toLowerCase()
      return terms.every((t) => text.includes(t))
    })
    summary.replaceChildren(
      el('strong', order.length > 1 ? conditionsLabel(changed.length + ' 项条件有差异', changed.length + ' conditions differ') : conditionsLabel('仅 1 条曲线', 'One curve only')),
      el('span', conditionsLabel(conditions.length + ' 项采集信息　' + source.length + ' 项来源信息', conditions.length + ' acquisition items · ' + source.length + ' source items')),
      el('span', order.length > 1 ? conditionsLabel('点击列名可更换对照', 'Click a column header to change the comparison') : conditionsLabel('可切换范围查看其他数据', 'Change scope to view other data')),
    )
    const table = el('table', '')
    const head = table.createTHead().insertRow()
    head.append(el('th', tab === 'source' ? conditionsLabel('来源与校验', 'Source and verification') : conditionsLabel('采集项目', 'Acquisition item')))
    for (let j = 0; j < order.length; j++) {
      const th = el('th', '')
      const id = order[j],
        name = data.names[j]
      const title = btn('', () => request(id))
      title.append(el('small', j === 0 ? conditionsLabel('对照 · ', 'Reference · ') + (id + 1) : conditionsLabel('数据 ', 'Data ') + (id + 1)), el('span', name))
      title.title = j === 0 ? name : conditionsLabel('用这列作为对照 · ', 'Compare against this column · ') + name
      title.disabled = j === 0
      th.append(title)
      head.append(th)
    }
    const body = table.createTBody()
    for (const row of matches) {
      const tr = body.insertRow()
      const key = el('th', row.field)
      key.scope = 'row'
      if (row.changed) key.className = 'different'
      tr.append(key)
      row.values.forEach((v, j) => {
        const cell = tr.insertCell()
        cell.className = row.marks[j] + (v === null ? ' absent' : '')
        if (typeof v === 'number') cell.classList.add('numeric')
        const label = short(v)
        if (label.length > 120) {
          const detail = el('details', '')
          detail.append(el('summary', label.slice(0, 75) + '…'), el('div', label))
          cell.append(detail)
        } else cell.textContent = label
        cell.title = v === null ? conditionsLabel('这份记录没有提供此项', 'This record does not include this item') : label
      })
    }
    box.replaceChildren(table)
    if (!matches.length) {
      const label = search.value
        ? conditionsLabel('没有符合检索的项目', 'No matching items')
        : tab === 'changed'
          ? conditionsLabel('已记录的条件没有差异', 'No differences in recorded conditions')
          : conditionsLabel('这组数据没有文件来源信息', 'No file-source information for these data')
      box.append(el('p', label))
    }
    box.scrollLeft = 0
    box.scrollTop = 0
  }
  async function request(first) {
    const ticket = ++version
    const ids = groups[scope.value].slice()
    if (ids.includes(first)) ids.unshift(...ids.splice(ids.indexOf(first), 1))
    exportButton.disabled = true
    text('feedback', '')
    const report = await api('metadata', { ids })
    if (version !== ticket || !pane.isConnected) return
    order = ids
    data = report
    exportButton.disabled = false
    draw()
  }
  scope.onchange = () => guard(() => request())
  search.oninput = draw
  dialog(conditionsLabel('采集条件对照', 'Acquisition condition comparison'), [pane])
  await request(selected[0])
}
