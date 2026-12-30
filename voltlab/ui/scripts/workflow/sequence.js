'use strict'

function openDesign(r, index = -1) {
  if (pendingScale) return
  rememberPlan()
  legacyFields = r.legacyFields || null
  macroOrigin = r.macro || null
  edit = index
  planDetails = 'full'
  applySettings(r, 'wave')
  method(r.tech, r.fields, r.currentBasis)
  associate(null)
  setBasis(r.basis)
  $('name').value = r.name
  text('enqueue', edit < 0 ? '加入实验序列' : '保存修改')
  switchView('wave')
}

function table(rows, info) {
  queue = rows
  projectMenu.check()
  edit = -1
  macroOrigin = null
  text('enqueue', '加入实验序列')
  $('queue').innerHTML = '<tr><th>名称</th><th>方法</th><th>条件</th><th>时长</th><th>操作</th></tr>'
  if (!rows.length) {
    const td = $('queue').insertRow().insertCell()
    td.colSpan = 5
    td.textContent = '尚未编排实验。设置左侧参数后，可加入单项或批量设置扫速。'
  }
  rows.forEach((r, i) => {
    const tr = $('queue').insertRow()
    const waiting = r.waitBefore?.trim()
    const brief = waiting && waiting.length > 20 ? waiting.slice(0, 20) + '…' : waiting
    const condition = info[i].note + (brief ? ' · 人工等待：' + brief : '')
    for (const t of [
      r.name,
      code(r.tech),
      condition,
      (info[i].stopCondition?.timeLimitS != null ? '≤ ' : '') + time(info[i].duration),
    ])
      tr.insertCell().textContent = t
    if (waiting) tr.cells[2].title = info[i].note + ' · 人工等待：' + waiting
    const ops = tr.insertCell()
    const waitButton = btn(waiting ? '编辑等待' : '人工等待', () => editWaiting(rows, i))
    waitButton.title = '在 ' + r.name + ' 试读前设置人工等待'
    waitButton.setAttribute('aria-label', waitButton.title)
    ops.append(
      btn('编辑', () => openDesign(r, i)),
      waitButton,
      btn('移除', () => replace(rows.filter((_, j) => j !== i))),
    )
    if (i)
      ops.append(
        btn('↑', () => {
          let a = rows.slice()
          a.splice(i, 1)
          a.splice(i - 1, 0, r)
          return replace(a)
        }),
      )
  })
  text('total', rows.length + ' 项')
  $('save').disabled = !rows.length
  $('trialQueue').disabled = !rows.length
}
function editWaiting(rows, index) {
  if (pendingScale || queue !== rows) return
  const prior = rows[index]
  const note = el('input', '')
  note.id = 'waitBeforeNote'
  note.maxLength = 160
  note.value = prior.waitBefore || '请确认下一项样品与电解液条件已准备好'
  note.setAttribute('aria-label', '人工等待说明')

  async function update(instruction) {
    if (queue !== rows || rows[index] !== prior) throw Error('实验序列已变化，请重新打开')
    const next = rows.slice()
    next[index] = { ...prior }
    if (instruction) next[index].waitBefore = instruction
    else delete next[index].waitBefore
    const data = await api('queue', next)
    if (queue !== rows) throw Error('实验序列已变化，请重新打开')
    // Changing only queue metadata must not discard unsaved parameters
    // currently being edited in the left-hand form.
    const draft = { edit, name: $('name').value, macroOrigin }
    table(next, data)
    edit = draft.edit
    macroOrigin = draft.macroOrigin
    $('name').value = draft.name
    text('enqueue', edit < 0 ? '加入实验序列' : '保存修改')
    projectMenu.check()
    $('box').close()
  }

  dialog('运行前人工等待', [
    el(
      'p',
      '在第 ' +
        (index + 1) +
        ' 项（' +
        prior.name +
        '）之前等待人工确认。仅用于本地连续试读；本项尚未开始。',
    ),
    line('等待说明', note),
    el('p', '例如：更换样品、补加电解液、确认连接。试读时必须明确点击继续；关闭等待提示会停止序列。'),
    ...(prior.waitBefore ? [btn('取消此等待', () => update(''))] : []),
    btn('取消', () => $('box').close()),
    btn('保存等待', () => {
      const instruction = note.value.trim()
      if (!instruction) throw Error('请填写等待说明，或取消此等待')
      return update(instruction)
    }),
  ])
}
async function replace(rows) {
  const data = rows.length ? await api('queue', rows) : []
  table(rows, data)
  $('name').value = code(tech) + '_' + String(queue.length + 1).padStart(2, '0')
}
async function submit() {
  if (pendingScale) return
  const a = queue.slice()
  const draft = row()
  if (edit >= 0 && a[edit]?.waitBefore) draft.waitBefore = a[edit].waitBefore
  a[edit < 0 ? a.length : edit] = draft
  await replace(a)
  // Explicitly adding or updating this validated experiment is a confirmation;
  // opening/reordering an old sequence calls replace() alone and does not write.
  try {
    await rememberConfirmedPlan(draft)
    status('已保存实验并记住本次条件')
  } catch (e) {
    status('实验已保存；未能记住本次条件：' + e.message, true)
  }
}
function series() {
  const n = el('input', '')
  n.value = '3'
  const rates = el('input', '')
  rates.value = tech === 'tafel' ? '0.5,1,2,5,10' : '10,20,40,60,80,100'
  const scan = 'v' in fields() || 'slow' in fields()
  const use = select([['repeat', '重复当前条件'], ...(scan ? [['rates', '不同扫速']] : [])])
  const input = line('重复次数', n),
    ratesLine = line('扫速 / mV s⁻¹', rates)
  ratesLine.hidden = true
  use.onchange = () => {
    input.hidden = use.value === 'rates'
    ratesLine.hidden = !input.hidden
  }
  dialog('批量加入序列', [
    line('方式', use),
    input,
    ratesLine,
    btn('加入序列', async () => {
      const count = Number(n.value)
      if (use.value === 'repeat' && (!Number.isInteger(count) || count < 1 || count > 500))
        throw Error('重复次数限 1 至 500')
      const a =
        use.value === 'rates' ? rates.value.replaceAll('，', ',').split(',') : Array(count).fill(null)
      const rows = a.map((v, i) => {
        const r = row()
        if (v !== null) r.fields['v' in r.fields ? 'v' : 'slow'] = v.trim()
        r.name += '_' + (i + 1)
        return r
      })
      await replace([...queue, ...rows])
      try {
        await rememberConfirmedPlan(rows[0])
        status('已加入实验序列并记住本次条件')
      } catch (e) {
        status('序列已保存；未能记住本次条件：' + e.message, true)
      }
      $('box').close()
    }),
  ])
}
