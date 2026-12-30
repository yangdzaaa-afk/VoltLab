'use strict'

// Work on a copy until Apply. A pasted block replaces exactly its rectangle.
function editSequence(key) {
  const input = $('field_' + key)
  const mixed = key === 'sequence'
  const currents = key === 'currents'
  const currentUnit = currentEntryBasis === 'density' ? 'mA cm⁻²' : 'mA'
  const cols = mixed
    ? ['起点 V', '终点 V', '扫速 mV/s', '阶跃 V', '时长 s']
    : [currents ? '电流 ' + currentUnit : '电位 V', '时长 s']
  const limit = mixed ? 6 : 12
  const initial = input.value
    .replaceAll('，', ',')
    .replaceAll('：', ':')
    .split(',')
    .map((s) => {
      const values = s.split(':')
      return cols.map((_, j) => (j === cols.length - 1 ? values.slice(j).join(':') : (values[j] ?? '')))
    })
  if (initial.length > limit) throw Error('最多 ' + limit + ' 行，请先检查分步表文本')
  const context = row()
  const table = el('table', '')
  table.className = 'stepEditor'
  const header = table.createTHead().insertRow()
  for (const title of ['序号', ...cols, '行操作']) header.append(el('th', title))
  const body = table.createTBody()
  const pane = el('div', '')
  pane.className = 'stepPane' + (mixed ? ' mixed' : '')
  pane.append(table)
  const report = el('div', '')
  report.className = 'stepEstimate'
  report.setAttribute('aria-live', 'polite')
  const count = el('small', '')
  const note = el('p', '')
  note.className = 'stepNotice'
  note.setAttribute('role', 'status')
  let tick = 0,
    wait,
    checked = ''
  const number = /^[+-]?(?:\d+\.?\d*|\.\d+)(?:e[+-]?\d+)?$/i
  const clean = (s) => s.trim().replaceAll('−', '-')
  const valid = (s) => number.test(s) && Number.isFinite(Number(s))
  function rows() {
    return Array.from(body.rows, (r) => Array.from(r.querySelectorAll('input'), (f) => clean(f.value)))
  }
  function compact(values) {
    return values.map((v) => v.join(':')).join(',')
  }
  function check() {
    const serial = ++tick
    clearTimeout(wait)
    checked = ''
    apply.disabled = true
    text('feedback', '')
    note.textContent = ''
    report.classList.remove('error')
    const values = rows()
    let issue = ''
    values.forEach((r, i) =>
      r.forEach((s, j) => {
        const ok = valid(s)
        body.rows[i].cells[j + 1].firstChild.setAttribute('aria-invalid', String(!ok))
        if (!ok && !issue) issue = '请在第 ' + (i + 1) + ' 行填写有效的' + cols[j].split(' ')[0]
      }),
    )
    if (issue) {
      report.textContent = issue
      report.classList.add('error')
      return
    }
    report.textContent = '核对时序…'
    const value = compact(values)
    wait = setTimeout(async () => {
      try {
        const d = await api('guideSetting', { ...context, fields: { ...context.fields, [key]: value } })
        if (serial !== tick || !report.isConnected) return
        const info = [d.note, time(d.duration)]
        if (d.samples != null) info.push(d.samples.toLocaleString('zh-CN') + ' 点')
        const clock = d.recording.find(([k]) => k === '预计间隔')
        if (clock) info.push('每 ' + clock[1] + ' 记录')
        report.replaceChildren(el('strong', info.join('　·　')))
        for (const w of d.warnings) report.append(el('span', w))
        checked = value
        apply.disabled = false
      } catch (e) {
        if (serial !== tick || !report.isConnected) return
        report.textContent = e.message
        report.classList.add('error')
      }
    }, 100)
  }
  function paste(event, i, j) {
    const pasted = event.clipboardData?.getData('text/plain') || ''
    if (!/[\t\n\r,，]/.test(pasted)) return
    event.preventDefault()
    const fail = (reason) => {
      note.textContent = ''
      text('feedback', '未粘贴。' + reason)
    }
    if (pasted.length > 16000) return fail('请只复制所需的数字区域')
    const lines = pasted.replace(/\r\n?/g, '\n').replace(/\n+$/, '').split('\n')
    if (i + lines.length > limit) return fail('从当前行开始最多可放 ' + (limit - i) + ' 行')
    const block = lines.map((s) => s.split(/[\t,，]/).map(clean))
    if (block.some((r) => r.length !== block[0].length || j + r.length > cols.length))
      return fail('列数不一致或超出表格，请从对应列开始')
    if (!block.flat().every(valid)) return fail('只支持数值，请检查表头、空格和缺失项')
    const all = rows()
    block.forEach((r, k) => {
      if (i + k === all.length) all.push(cols.map(() => ''))
      r.forEach((s, c) => (all[i + k][j + c] = s))
    })
    paint(all, i, j)
    note.textContent = '已填入第 ' + (i + 1) + ' 至 ' + (i + block.length) + ' 行，其他单元格保留'
  }
  function move(i, to) {
    const all = rows()
    all.splice(to, 0, all.splice(i, 1)[0])
    paint(all, to)
  }
  function paint(values, focus = -1, column = 0) {
    body.replaceChildren()
    count.textContent = values.length + ' / ' + limit + ' 行'
    add.disabled = values.length >= limit
    values.forEach((rowValues, i) => {
      const r = body.insertRow()
      r.insertCell().textContent = i + 1
      rowValues.forEach((v, j) => {
        const f = el('input', '')
        f.value = v
        f.spellcheck = false
        f.autocomplete = 'off'
        f.setAttribute('aria-label', '第 ' + (i + 1) + ' 行 ' + cols[j])
        f.onpaste = (event) => paste(event, i, j)
        f.onkeydown = (event) => {
          if (event.key !== 'Enter') return
          event.preventDefault()
          const target = i + (event.shiftKey ? -1 : 1)
          body.rows[target]?.cells[j + 1].firstChild.select()
        }
        r.insertCell().append(f)
      })
      const cell = r.insertCell()
      function action(label, title, fn, disabled) {
        const b = btn(label, fn)
        b.disabled = disabled
        b.title = title + '第 ' + (i + 1) + ' 行'
        b.setAttribute('aria-label', b.title)
        cell.append(b)
      }
      action('↑', '上移', () => move(i, i - 1), !i)
      action('↓', '下移', () => move(i, i + 1), i === values.length - 1)
      action(
        '复制',
        '复制',
        () => {
          const all = rows()
          all.splice(i + 1, 0, [...all[i]])
          paint(all, i + 1)
        },
        add.disabled,
      )
      action(
        '移除',
        '移除',
        () => {
          const all = rows()
          all.splice(i, 1)
          paint(all, Math.min(i, all.length - 1))
        },
        values.length === 1,
      )
    })
    check()
    if (focus >= 0) {
      const field = body.rows[focus].cells[column + 1].firstChild
      field.focus()
      field.select()
    }
  }
  const add = btn('＋ 增加一行', () => paint([...rows(), cols.map(() => '')], body.rows.length))
  const apply = btn('应用分步表', () => {
    if (
      !checked ||
      compact(rows()) !== checked ||
      !input.isConnected ||
      JSON.stringify(row()) !== JSON.stringify(context)
    )
      throw Error('实验条件已更改，请核对后重新打开分步表')
    input.value = checked
    $('box').close()
    schedule(0)
  })
  apply.className = 'primary'
  const actions = el('div', '')
  actions.className = 'stepActions'
  actions.append(
    add,
    count,
    btn('恢复原表', () => paint(initial)),
    apply,
  )
  const hint = el(
    'p',
    '可从 Excel 或 Origin 复制数字，选中起始格后按 Ctrl + V 粘贴。' +
      (mixed ? '起止相同跳过扫描，时长填 0 跳过阶跃。' : '回车移到下一行。'),
  )
  const name = mixed ? '扫描与阶跃' : currents ? '多电流阶跃' : '多电位阶跃'
  const basis = currents ? currentUnit : $('basis').value === 'rhe' ? 'V vs. RHE' : 'V vs. 参比电极'
  dialog(name + '　·　' + basis, [hint, pane, report, actions, note])
  table.oninput = check
  paint(initial)
}
