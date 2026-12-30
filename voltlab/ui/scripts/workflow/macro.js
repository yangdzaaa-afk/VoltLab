'use strict'
let macroOrigin = null
async function importMacro(template = null) {
  if (pendingScale) return
  const result = await api('readMacro', { ...planConditions(), template })
  if (!result) return
  const main = el('section', ''),
    intro = el('div', ''),
    columns = el('div', '')
  main.id = 'macroView'
  intro.className = 'macroStats'
  columns.className = 'macroColumns'
  const n = result.runs.length
  intro.append(
    el('strong', result.file),
    el('span', n + ' 次运行'),
    el('span', result.bin + ' 次保存 BIN'),
    el('span', result.txt + ' 次另存文本'),
  )
  if (result.delay) intro.append(el('span', '等待 ' + time(result.delay)))
  const notice = el(
    'p',
    '按原始参比电位读取；完整的实验参比条件用于 RHE 对照，缺失时不换算。仅导入方案，所有命令均不执行。',
  )
  const list = el('div', ''),
    sheet = el('table', ''),
    info = el('div', '')
  list.className = 'macroList'
  info.className = 'macroReview'
  const head = el('thead', ''),
    hdr = el('tr', ''),
    body = el('tbody', '')
  for (const t of ['选择', '行号', '方法', '记录名', '主要条件', '状态']) hdr.append(el('th', t))
  head.append(hdr)
  sheet.append(head, body)
  list.append(sheet)
  columns.append(list, info)
  const overrides = new Map(),
    checks = []
  const count = el('small', '')
  const foot = el('div', '')
  foot.className = 'macroActions'
  const accept = btn('追加到实验序列', async () => {
    const rows = result.runs.flatMap((e, i) => {
      if (!checks[i].checked || !e.row) return []
      const copy = structuredClone(e.row)
      for (const key of e.missing) {
        const input = overrides.get(e.tech + '_' + key)
        if (input) {
          copy.fields[key] = input.value
          if (!copy.macro.supplement) copy.macro.supplement = {}
          copy.macro.supplement[key] = input.value
        }
      }
      return [copy]
    })
    if (!rows.length) throw Error('请选择可预览的行')
    const pos = queue.length
    await replace([...queue, ...rows])
    $('box').close()
    switchView('wave')
    $('queue').rows[pos + 1]?.querySelector('button')?.click()
    status('已追加 ' + rows.length + ' 项，原宏和原保存路径保持不变')
  })
  accept.className = 'primary'
  accept.id = 'macroAppend'
  function update() {
    const size = checks.filter((c) => c.checked).length
    count.textContent = '已选 ' + size + ' / ' + n + ' 项'
    accept.disabled = !size
  }
  function render(e, index) {
    for (const r of body.rows) r.classList.toggle('active', r.sectionRowIndex === index)
    info.replaceChildren(el('h2', e.name))
    if (e.error) info.append(el('p', e.error))
    const r = e.row || e.draft
    if (!r) return
    const origin = r.macro
    const notes = [...e.notes]
    if (origin.before.length)
      notes.push('前置步骤 ' + origin.before.map((x) => x.type + ' ' + time(x.seconds)).join('、'))
    if (origin.limit)
      notes.push(
        '终止设置 ' +
          {
            overflow: '电流溢出',
            charge: '|Q| ≥ ' + origin.limit.value + ' C',
            above: '|I| ≥ ' + origin.limit.value + ' A',
            below: '|I| ≤ ' + origin.limit.value + ' A',
            steady: '信号变化量 ' + origin.limit.value,
          }[origin.limit.mode],
      )
    if (notes.length) info.append(el('p', notes.join('。')))
    if (e.missing.length) {
      const sub = el('strong', '未写入宏的参数 · 同方法共用')
      info.append(sub)
      for (const key of e.missing) {
        const id = e.tech + '_' + key
        if (!overrides.has(id)) {
          const input = choices[key] ? select(choices[key]) : el('input', '')
          input.value = r.fields[key]
          input.id = 'review_' + id
          overrides.set(id, input)
        }
        info.append(line(fieldName(e.tech, key), overrides.get(id)))
      }
    }
    const details = el('details', '')
    details.open = !e.missing.length
    details.append(el('summary', '宏中指定的参数'))
    for (const [key, value] of Object.entries(origin.inputs)) details.append(el('p', key + '　' + value))
    if (e.saves.length)
      details.append(el('p', e.saves.map((s) => s.kind.toUpperCase() + '　' + s.name).join('\n')))
    info.append(details)
  }
  result.runs.forEach((e, i) => {
    const tr = body.insertRow(),
      check = el('input', '')
    check.type = 'checkbox'
    check.disabled = !e.row
    check.checked = !!e.row
    check.title = '选择第 ' + e.line + ' 行'
    check.onchange = update
    tr.insertCell().append(check)
    for (const value of [
      e.line,
      e.tech ? code(e.tech) : '未知',
      e.name,
      e.summary?.note || '—',
      e.error ? '缺参数' : e.missing.length ? '核对 ' + e.missing.length + ' 项' : '可预览',
    ])
      tr.insertCell().textContent = value
    if (!e.row) tr.className = 'blocked'
    tr.onclick = () => render(e, i)
    checks.push(check)
  })
  const selectAll = btn('全选', () => {
    checks.forEach((c) => (c.checked = !c.disabled))
    update()
  })
  const erase = btn('清除选择', () => {
    checks.forEach((c) => (c.checked = false))
    update()
  })
  foot.append(selectAll, erase, count)
  if (result.runs.some((e) => !e.tech)) {
    const use = btn('用当前 ' + code(tech) + ' 模板补全缺失方法', () => importMacro(row()))
    use.id = 'macroTemplate'
    foot.append(use)
  }
  const spacer = el('span', '')
  spacer.className = 'spacer'
  foot.append(spacer, accept)
  const warnings = el('details', '')
  if (result.issues.length) {
    warnings.append(el('summary', '有 ' + result.issues.length + ' 项指令需另行核对'))
    for (const item of result.issues) warnings.append(el('p', '第 ' + item.line + ' 行 · ' + item.text))
  } else warnings.hidden = true
  main.append(intro, notice, warnings, columns, foot)
  dialog('从辰华宏导入实验', [main])
  render(result.runs[0], 0)
  update()
}
