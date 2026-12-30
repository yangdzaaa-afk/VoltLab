'use strict'

async function openGrid() {
  const query = payload()
  if (!query.ids.length) throw Error('请先选择数据')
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
  chart.title = '当前查看的数据列'
  position.type = 'number'
  position.min = '1'
  position.value = '1'
  position.id = 'gotoPoint'
  position.title = '点号，回车跳转'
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
  const raw = btn('原始数据', () => change(false)),
    displayed = btn('图中数据', () => change(true))
  raw.id = 'gridRaw'
  displayed.id = 'gridDerived'
  async function change(yes) {
    const at = Number(position.value) - 1
    derived = yes
    if (d?.options.length > 1) chart.replaceChildren()
    await show(Number.isInteger(at) ? at : 0)
  }
  const prev = btn('上页', () => show(Math.max(0, pos - chunk))),
    next = btn('下页', () => show(pos + chunk))
  const first = btn('首行', () => show(0)),
    last = btn('末行', () => show(Math.max(0, d.total - chunk), true))
  const jump = btn('跳转', go)
  function go() {
    const n = Number(position.value)
    if (!Number.isInteger(n) || n < 1 || n > d.total) throw Error('请输入 1 到 ' + d.total + ' 的点号')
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
    btn('导出 ' + type.toUpperCase(), async () => text('feedback', await api(type, ask())))
  const csvSave = save('csv'),
    tsvSave = save('tsv')
  tsvSave.title = '普通数值表，不附加采集条件'
  const holder = el('span', '')
  holder.append(raw, displayed)
  bar.append(holder, chart, el('span', ''), csvSave, tsvSave)
  bar.children[2].className = 'spacer'
  pages.append(first, prev, next, last, count, el('span', ''), el('small', '点号'), position, jump)
  pages.children[5].className = 'spacer'
  if (playing) pages.append(btn('更新', () => show(pos)))
  sheet.append(scroll, meta)
  main.append(bar, sheet, pages)
  dialog('数据表', [main])
  async function show(at = 0, tail = false) {
    const ticket = ++serialGrid
    text('feedback', '')
    raw.classList.toggle('chosen', !derived)
    displayed.classList.toggle('chosen', derived)
    csvSave.textContent = derived ? '导出 CSV' : 'CSV（含条件）'
    csvSave.title = derived ? '普通数值表' : '原始数据及其已记录采集条件，可重新导入，末列保存条件'
    const request = ask(at)
    const record = await api('dataTable', request)
    if (ticket !== serialGrid || !main.isConnected) return
    d = record
    const grid = el('table', ''),
      th = el('thead', ''),
      tr = el('tr', '')
    for (const key of ['点号', ...d.headers]) tr.append(el('th', key))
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
      ' 点'
    first.disabled = prev.disabled = pos === 0
    next.disabled = last.disabled = pos + d.rows.length >= d.total
    chart.replaceChildren(...d.options.map((s, i) => new Option(s, i)))
    chart.selectedIndex = request.index
    meta.replaceChildren(el('h2', derived ? '当前分析' : '采集条件'))
    function entry(k, v) {
      meta.append(el('dt', k), el('dd', v))
    }
    entry('文件或曲线', d.name)
    entry('本表点数', d.total.toLocaleString())
    if (derived) {
      entry('分析方式', $('modes').querySelector('.selected')?.textContent || '曲线')
      if (query.o.recipe?.length) entry('处理步骤', query.o.recipe.length + ' 项')
      entry('数值单位', '与当前图中坐标一致')
    } else {
      for (const [k, v] of Object.entries(d.meta)) if (k !== 'SHA-256') entry(k, v)
      if (d.meta['SHA-256']) entry(d.meta['格式'] === 'VoltLab 原始 CSV/1' ? '当前 CSV SHA-256' : '原文件 SHA-256', d.meta['SHA-256'])
    }
    if (playing || +query.o.limit < 100) entry('范围', '仅列出查看时已显示的数据')
    meta.scrollTop = 0
    $('title').textContent = '数据表'
  }
  await show()
}
