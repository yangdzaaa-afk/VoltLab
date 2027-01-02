'use strict'

const gridText = (zh, en) =>
  typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)

async function openGrid() {
  const query = payload()
  if (!query.ids.length) throw Error(gridText('请先选择数据', 'Select data first'))
  const main = el('section', ''),
    bar = el('div', ''),
    pages = el('div', '')
  main.id = 'gridView'
  bar.className = 'gridTools'
  pages.className = 'gridTools'
  const chart = select([]),
    position = el('input', ''),
    count = el('small', ''),
    scroll = el('div', ''),
    meta = el('dl', ''),
    sheet = el('div', '')
  chart.id = 'gridChannel'
  chart.title = gridText('当前查看的数据列', 'Currently displayed data column')
  position.type = 'number'
  position.min = '1'
  position.value = '1'
  position.id = 'gotoPoint'
  position.title = gridText('点号，回车跳转', 'Point number; press Enter to jump')
  scroll.id = 'dataSheet'
  sheet.id = 'sheetFrame'
  meta.id = 'dataFields'
  let pos = 0,
    chunk = 100,
    d,
    serialGrid = 0,
    derived = false
  function ask(start = pos) {
    return {
      ...query,
      derived,
      live: playing,
      index: Math.max(0, chart.selectedIndex),
      start,
      size: chunk,
    }
  }
  const raw = btn(gridText('原始数据', 'Raw data'), () => change(false)),
    displayed = btn(gridText('图中数据', 'Plotted data'), () => change(true))
  raw.id = 'gridRaw'
  displayed.id = 'gridDerived'
  async function change(yes) {
    const at = Number(position.value) - 1
    derived = yes
    if (d?.options.length > 1) chart.replaceChildren()
    await show(Number.isInteger(at) ? at : 0)
  }
  const prev = btn(gridText('上页', 'Previous'), () => show(Math.max(0, pos - chunk))),
    next = btn(gridText('下页', 'Next'), () => show(pos + chunk))
  const first = btn(gridText('首行', 'First row'), () => show(0)),
    last = btn(gridText('末行', 'Last row'), () => show(Math.max(0, d.total - chunk), true))
  const jump = btn(gridText('跳转', 'Go'), go)
  function go() {
    const n = Number(position.value)
    if (!Number.isInteger(n) || n < 1 || n > d.total) throw Error(gridText(`请输入 1 到 ${d.total} 的点号`, `Enter a point number between 1 and ${d.total}`))
    return show(n - 1)
  }
  position.onkeydown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault()
      guard(go)
    }
  }
  chart.onchange = () => guard(() => show(0))
  const save = (type) =>
    btn(gridText('导出 ', 'Export ') + type.toUpperCase(), async () => text('feedback', await api(type, ask())))
  const csvSave = save('csv'),
    tsvSave = save('tsv')
  tsvSave.title = gridText('普通数值表，不附加采集条件', 'Numeric table without acquisition conditions')
  const holder = el('span', '')
  holder.append(raw, displayed)
  bar.append(holder, chart, el('span', ''), csvSave, tsvSave)
  bar.children[2].className = 'spacer'
  let exchange
  if (typeof chiExchangeAvailable === 'function' && chiExchangeAvailable()) {
    exchange = btn(gridText('CHI 原始 TXT…', 'CHI raw TXT…'), () => {
      if (derived || query.ids.join() !== checked().join())
        throw Error(gridText('请重新打开原始数据表。', 'Reopen the raw data table.'))
      return exportChiCvDialog(openGrid)
    })
    exchange.id = 'gridChiTxt'
    bar.append(exchange)
  }
  pages.append(first, prev, next, last, count, el('span', ''), el('small', gridText('点号', 'Point')), position, jump)
  pages.children[5].className = 'spacer'
  if (playing) pages.append(btn(gridText('更新', 'Refresh'), () => show(pos)))
  sheet.append(scroll, meta)
  main.append(bar, sheet, pages)
  dialog(gridText('数据表', 'Data table'), [main])
  async function show(at = 0, tail = false) {
    const ticket = ++serialGrid
    text('feedback', '')
    raw.classList.toggle('chosen', !derived)
    displayed.classList.toggle('chosen', derived)
    csvSave.textContent = derived ? gridText('导出 CSV', 'Export CSV') : gridText('CSV（含条件）', 'CSV (with conditions)')
    csvSave.title = derived ? gridText('普通数值表', 'Numeric table') : gridText('原始数据及其已记录采集条件，可重新导入，末列保存条件', 'Raw data with recorded acquisition conditions; reimportable, conditions in the final column')
    if (exchange) exchange.hidden = derived
    const request = ask(at)
    const record = await api('dataTable', request)
    if (ticket !== serialGrid || !main.isConnected) return
    d = record
    const grid = el('table', ''),
      th = el('thead', ''),
      tr = el('tr', '')
    for (const key of [gridText('点号', 'Point'), ...d.headers]) tr.append(el('th', key))
    th.append(tr)
    grid.append(th)
    const body = el('tbody', '')
    d.rows.forEach((values, j) => {
      const row = body.insertRow()
      row.insertCell().textContent = d.start + j + 1
      row.onclick = () => {
        body.querySelector('.active')?.classList.remove('active')
        row.classList.add('active')
        position.value = d.start + j + 1
      }
      for (const v of values) {
        const cell = row.insertCell()
        cell.textContent = String(+v.toPrecision(11))
        cell.title = String(v)
      }
    })
    grid.append(body)
    scroll.replaceChildren(grid)
    pos = d.start
    scroll.scrollTop = tail ? scroll.scrollHeight : 0
    if (tail) body.lastElementChild.click()
    else body.firstElementChild.click()
    position.max = d.total
    count.textContent =
      (pos + 1).toLocaleString() +
      ' – ' +
      (pos + d.rows.length).toLocaleString() +
      ' / ' +
      d.total.toLocaleString() +
      gridText(' 点', ' points')
    first.disabled = prev.disabled = pos === 0
    next.disabled = last.disabled = pos + d.rows.length >= d.total
    chart.replaceChildren(...d.options.map((s, i) => new Option(s, i)))
    chart.selectedIndex = request.index
    meta.replaceChildren(el('h2', derived ? gridText('当前分析', 'Current analysis') : gridText('采集条件', 'Acquisition conditions')))
    function entry(k, v) {
      meta.append(el('dt', k), el('dd', v))
    }
    entry(gridText('文件或曲线', 'File or curve'), d.name)
    entry(gridText('本表点数', 'Points in this table'), d.total.toLocaleString())
    if (derived) {
      entry(gridText('分析方式', 'Analysis method'), $('modes').querySelector('.selected')?.textContent || gridText('曲线', 'Curve'))
      if (query.o.recipe?.length) entry(gridText('处理步骤', 'Processing steps'), query.o.recipe.length + gridText(' 项', ' steps'))
      entry(gridText('数值单位', 'Data units'), gridText('与当前图中坐标一致', 'Same as the current plot axes'))
    } else {
      for (const [k, v] of Object.entries(d.meta)) if (k !== 'SHA-256') entry(k, v)
      if (d.meta['SHA-256']) entry(d.meta['格式'] === 'VoltLab 原始 CSV/1' ? gridText('当前 CSV SHA-256', 'Current CSV SHA-256') : gridText('原文件 SHA-256', 'Source file SHA-256'), d.meta['SHA-256'])
    }
    if (playing || +query.o.limit < 100) entry(gridText('范围', 'Extent'), gridText('仅列出查看时已显示的数据', 'Only data displayed when the table was opened'))
    meta.scrollTop = 0
    $('title').textContent = gridText('数据表', 'Data table')
  }
  await show()
}
