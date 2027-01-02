'use strict'
const macroLabel = (zh, en) => typeof planLabel === 'function' ? planLabel(zh, en) : zh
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
    el('span', macroLabel(n + ' 次运行', n + ' runs')),
    el('span', macroLabel(result.bin + ' 次保存 BIN', result.bin + ' BIN saves')),
    el('span', macroLabel(result.txt + ' 次另存文本', result.txt + ' text saves')),
  )
  if (result.delay) intro.append(el('span', macroLabel('等待 ', 'Wait ') + time(result.delay)))
  if (result.unresolved)
    intro.append(el('span', macroLabel('有无法导入的行，请手动选择', 'Some rows are invalid. Select rows manually.')))
  if (queue.length + n > 32)
    intro.append(el('span', macroLabel('样品序列每批最多 32 项，请分批选择', 'Select batches of up to 32 sample steps.')))
  const notice = el(
    'p',
    macroLabel(
      '原始参比电位。预览保留宏信息。转为普通方案前请核对所选行和补入值。仅沿用保存名，不执行宏或写入原路径。样品序列启动后按 delay 倒计时，到时自动继续，期间可停止。加入后仍须审核并手动启动序列。',
      'Raw reference. Preview retains macro details. Review selected rows and defaults before conversion. Only save names carry over. No commands or file writes. After start, the sample sequence counts down and continues automatically unless stopped. Review and start the sequence separately.',
    ),
  )
  const list = el('div', ''),
    sheet = el('table', ''),
    info = el('div', '')
  list.className = 'macroList'
  info.className = 'macroReview'
  const head = el('thead', ''),
    hdr = el('tr', ''),
    body = el('tbody', '')
  for (const t of [macroLabel('选择', 'Select'), macroLabel('行号', 'Line'), macroLabel('方法', 'Method'), macroLabel('记录名', 'Record name'), macroLabel('主要条件', 'Key conditions'), macroLabel('状态', 'Status')]) hdr.append(el('th', t))
  head.append(hdr)
  sheet.append(head, body)
  list.append(sheet)
  columns.append(list, info)
  const overrides = new Map(),
    checks = []
  const count = el('small', '')
  const foot = el('div', '')
  foot.className = 'macroActions'
  async function append(convert) {
    const rows = result.runs.flatMap((e, i) => {
      if (!checks[i].checked) return []
      const source = convert ? e.plan : e.row
      if (!source) throw Error(e.blocked || e.error)
      const copy = structuredClone(source)
      for (const key of e.missing) {
        const input = overrides.get(e.tech + '_' + key)
        if (input) {
          copy.fields[key] = input.value
          if (convert) continue
          if (!copy.macro.supplement) copy.macro.supplement = {}
          copy.macro.supplement[key] = input.value
        }
      }
      return [copy]
    })
    if (!rows.length) throw Error(macroLabel('请选择可预览的行', 'Select rows available for preview.'))
    const pos = queue.length
    await replace([...queue, ...rows])
    $('box').close()
    switchView('wave')
    if (!convert) $('queue').rows[pos + 1]?.querySelector('button')?.click()
    status(convert
      ? macroLabel('已加入 ' + rows.length + ' 项普通方案，请审核后启动序列', rows.length + ' plans added. Review before starting.')
      : macroLabel('已追加 ' + rows.length + ' 项宏预览', rows.length + ' macro previews added.'))
  }
  const accept = btn(macroLabel('追加宏预览', 'Append previews'), () => append(false))
  accept.id = 'macroAppend'
  const convert = btn(macroLabel('已核对，转为普通方案', 'Reviewed · Add as plans'), () => append(true))
  convert.id = 'macroConvert'
  convert.className = 'primary'
  function update() {
    const size = checks.filter((c) => c.checked).length
    count.textContent = macroLabel('已选 ' + size + ' / ' + n + ' 项', 'Selected ' + size + ' / ' + n + ' items')
    accept.disabled = !size
    const blocked = result.runs.find((e, i) => checks[i].checked && !e.plan)
    convert.disabled = !size || !!blocked
    convert.title = blocked?.blocked || ''
  }
  function render(e, index) {
    for (const r of body.rows) r.classList.toggle('active', r.sectionRowIndex === index)
    info.replaceChildren(el('h2', e.name))
    if (e.blocked) info.append(el('strong', macroLabel('无法转换 · ', 'Cannot convert · ') + e.blocked))
    if (e.error && e.error !== e.blocked) info.append(el('p', e.error))
    if (e.plan?.delayBeforeS)
      info.append(el('strong', macroLabel('运行前自动延时 ', 'Delay before start ') + time(e.plan.delayBeforeS)))
    const r = e.row || e.draft
    if (!r) return
    const origin = r.macro
    const notes = [...e.notes]
    if (origin.before.length)
      notes.push(macroLabel('前置步骤 ', 'Preceding steps: ') + origin.before.map((x) => x.type + ' ' + time(x.seconds)).join('、'))
    if (origin.limit)
      notes.push(
        macroLabel('终止设置 ', 'Stop conditions: ') +
          {
            overflow: macroLabel('电流溢出', 'Current overflow'),
            charge: '|Q| ≥ ' + origin.limit.value + ' C',
            above: '|I| ≥ ' + origin.limit.value + ' A',
            below: '|I| ≤ ' + origin.limit.value + ' A',
            steady: macroLabel('信号变化量 ', 'Signal change ') + origin.limit.value,
          }[origin.limit.mode],
      )
    if (origin.limit?.mode === 'steady')
      notes.push((origin.controls.interval ?? 10) + ' s')
    if (notes.length) info.append(el('p', notes.join('。')))
    if (e.missing.length) {
      const sub = el('strong', macroLabel('未写入宏的参数 · 同方法共用', 'Parameters omitted from macro · shared within method'))
      info.append(sub)
      for (const key of e.missing) {
        const id = e.tech + '_' + key
        if (!overrides.has(id)) {
          const input = choices[key] ? select(typeof planChoices === 'function' ? planChoices(choices[key], e.tech, key, r.fields[key]) : choices[key]) : el('input', '')
          input.value = r.fields[key]
          input.id = 'review_' + id
          overrides.set(id, input)
        }
        info.append(line(fieldName(e.tech, key), overrides.get(id)))
      }
    }
    const details = el('details', '')
    details.open = !e.missing.length
    details.append(el('summary', macroLabel('宏中指定的参数', 'Parameters specified in macro')))
    for (const [key, value] of Object.entries(origin.inputs)) details.append(el('p', key + '　' + value))
    for (const key of ['note', 'header']) {
      if (origin.controls[key]) details.append(el('p', key + '　' + origin.controls[key]))
    }
    if (e.plan) {
      for (const [key, value] of Object.entries(e.plan.fields)) {
        if (!e.missing.includes(key) && value !== '') details.append(el('p', fieldName(e.tech, key) + '　' + value))
      }
    }
    if (e.saves.length)
      details.append(el('p', e.saves.map((s) => s.kind.toUpperCase() + '　' + s.name).join('\n')))
    info.append(details)
  }
  result.runs.forEach((e, i) => {
    const tr = body.insertRow(),
      check = el('input', '')
    check.type = 'checkbox'
    check.disabled = !e.row
    check.checked = !!e.row && !result.unresolved
    check.title = macroLabel('选择第 ' + e.line + ' 行', 'Select line ' + e.line)
    check.onchange = update
    tr.insertCell().append(check)
    for (const value of [
      e.line,
      e.tech ? code(e.tech) : macroLabel('未知', 'Unknown'),
      e.name,
      e.summary?.note || '—',
      !e.row ? macroLabel('无法导入', 'Unavailable') : e.blocked ? macroLabel('无法转换', 'Cannot convert') : e.missing.length ? macroLabel('核对 ' + e.missing.length + ' 项', 'Review ' + e.missing.length + ' items') : macroLabel('可转换', 'Ready to convert'),
    ])
      tr.insertCell().textContent = value
    if (e.blocked) tr.className = 'blocked'
    tr.onclick = () => render(e, i)
    checks.push(check)
  })
  const selectAll = btn(macroLabel('全选', 'Select all'), () => {
    checks.forEach((c) => (c.checked = !c.disabled))
    update()
  })
  const erase = btn(macroLabel('清除选择', 'Clear selection'), () => {
    checks.forEach((c) => (c.checked = false))
    update()
  })
  foot.append(selectAll, erase, count)
  if (result.runs.some((e) => !e.tech)) {
    const use = btn(macroLabel('用当前 ' + code(tech) + ' 模板补全缺失方法', 'Use current ' + code(tech) + ' template for missing methods'), () => importMacro(row()))
    use.id = 'macroTemplate'
    foot.append(use)
  }
  const spacer = el('span', '')
  spacer.className = 'spacer'
  foot.append(spacer, accept, convert)
  const warnings = el('details', '')
  if (result.issues.length) {
    warnings.append(el('summary', macroLabel('有 ' + result.issues.length + ' 项指令需另行核对', result.issues.length + ' instructions require further review')))
    for (const item of result.issues) warnings.append(el('p', macroLabel('第 ' + item.line + ' 行 · ', 'Line ' + item.line + ' · ') + item.text))
  } else warnings.hidden = true
  main.append(intro, notice, warnings, columns, foot)
  dialog(macroLabel('从辰华宏导入实验', 'Import experiments from CHI macro'), [main])
  render(result.runs[0], 0)
  update()
}
