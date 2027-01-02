'use strict'
const sequenceLabel = (zh, en) => typeof planLabel === 'function' ? planLabel(zh, en) : zh

let sequenceRuntime = ''
function sequenceTotal() {
  return queue.length ? sequenceLabel(queue.length + ' 项', queue.length === 1 ? '1 item' : queue.length + ' items') + sequenceRuntime : ''
}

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
  setPlanName(r.name)
  text('enqueue', edit < 0 ? sequenceLabel('加入序列', 'Add to sequence') : sequenceLabel('保存修改', 'Save changes'))
  switchView('wave')
}

function expandSequence(show) {
  const list = $('sequenceRows')
  const toggle = $('sequenceHeading')
  if (!list || !toggle?.setAttribute) return
  list.hidden = !show
  toggle.setAttribute('aria-expanded', String(show))
}

function table(rows, info) {
  queue = rows
  projectMenu.check()
  edit = -1
  macroOrigin = null
  text('enqueue', sequenceLabel('加入序列', 'Add to sequence'))
  $('queue').innerHTML = sequenceLabel('<tr><th>名称</th><th>方法</th><th>条件</th><th>时长</th><th>操作</th></tr>', '<tr><th>Name</th><th>Method</th><th>Conditions</th><th>Duration</th><th>Actions</th></tr>')
  if (!rows.length) {
    const td = $('queue').insertRow().insertCell()
    td.colSpan = 5
    td.textContent = sequenceLabel('用「加入序列」依次添加实验。', 'Use Add to sequence to queue experiments.')
  }
  rows.forEach((r, i) => {
    const tr = $('queue').insertRow()
    const waiting = r.waitBefore?.trim()
    const brief = waiting && waiting.length > 20 ? waiting.slice(0, 20) + '…' : waiting
    const condition = info[i].note + (brief ? sequenceLabel(' · 人工等待：', ' · Manual wait: ') + brief : '')
    for (const t of [
      r.name,
      code(r.tech),
      condition,
      r.tech === 'be' && info[i].stopCondition?.timeLimitS != null
        ? sequenceLabel('正式段 ', 'Main stage ') + info[i].stopCondition.timeLimitS + ' s'
        : (info[i].stopCondition?.timeLimitS != null ? '≤ ' : '') + time(info[i].duration),
    ])
      tr.insertCell().textContent = t
    if (tr.cells[2].dataset) tr.cells[2].dataset.planNote = info[i].note
    if (waiting) tr.cells[2].title = info[i].note + sequenceLabel(' · 人工等待：', ' · Manual wait: ') + waiting
    const ops = tr.insertCell()
    const waitButton = btn(waiting ? sequenceLabel('编辑等待', 'Edit wait') : sequenceLabel('人工等待', 'Manual wait'), () => editWaiting(rows, i))
    waitButton.title = sequenceLabel('在 ' + r.name + ' 运行前设置人工等待', 'Set a manual wait before ' + r.name)
    waitButton.setAttribute('aria-label', waitButton.title)
    ops.append(
      btn(sequenceLabel('编辑', 'Edit'), () => openDesign(r, i)),
      waitButton,
      btn(sequenceLabel('移除', 'Remove'), () => replace(rows.filter((_, j) => j !== i))),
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
  expandSequence(!!rows.length)
  const seconds = info.every(s => Number.isFinite(s.duration))
    ? info.reduce((sum, s, i) => sum + s.duration + Number(rows[i].delayBeforeS || 0), 0) : null
  sequenceRuntime = seconds === null || !rows.length ? '' : ' · ' + time(seconds)
  text('total', sequenceTotal())
  $('save').disabled = !rows.length
  $('trialQueue').disabled = !rows.length
  if ($('deviceQueue')) $('deviceQueue').disabled = !rows.length
  if ($('sampleQueue')) $('sampleQueue').disabled = $('sampleQueue').hidden || !rows.length
  if ($('frameQueue')) $('frameQueue').disabled = !rows.length
}
function editWaiting(rows, index) {
  if (pendingScale || queue !== rows) return
  const prior = rows[index]
  const note = el('input', '')
  note.id = 'waitBeforeNote'
  note.maxLength = 160
  note.value = prior.waitBefore || '请确认下一项样品与电解液条件已准备好'
  note.setAttribute('aria-label', sequenceLabel('人工等待说明', 'Manual wait instruction'))

  async function update(instruction) {
    if (queue !== rows || rows[index] !== prior) throw Error(sequenceLabel('实验序列已变化，请重新打开', 'Experiment sequence changed; reopen it.'))
    const next = rows.slice()
    next[index] = { ...prior }
    if (instruction) next[index].waitBefore = instruction
    else delete next[index].waitBefore
    const data = await api('queue', next)
    if (queue !== rows) throw Error(sequenceLabel('实验序列已变化，请重新打开', 'Experiment sequence changed; reopen it.'))
    // Changing only queue metadata must not discard unsaved parameters
    // currently being edited in the left-hand form.
    const draft = { edit, name: $('name').value, macroOrigin }
    table(next, data)
    edit = draft.edit
    macroOrigin = draft.macroOrigin
    $('name').value = draft.name
    text('enqueue', edit < 0 ? sequenceLabel('加入序列', 'Add to sequence') : sequenceLabel('保存修改', 'Save changes'))
    projectMenu.check()
    $('box').close()
  }

  dialog(sequenceLabel('运行前人工等待', 'Manual wait before run'), [
    el(
      'p',
      sequenceLabel('在第 ' + (index + 1) + ' 项（' + prior.name + '）开始前等待确认。', 'Wait for manual confirmation before item ' + (index + 1) + ' (' + prior.name + ').'),
    ),
    line(sequenceLabel('等待说明', 'Wait instruction'), note),
    el('p', sequenceLabel('确认准备就绪后再点击继续。关闭提示会停止序列。接线或保护范围变化时请重新核对方案。', 'Continue only when ready. Closing the prompt stops the sequence. Review the plan again if wiring or limits change.')),
    ...(prior.waitBefore ? [btn(sequenceLabel('取消此等待', 'Remove this wait'), () => update(''))] : []),
    btn(sequenceLabel('取消', 'Cancel'), () => $('box').close()),
    btn(sequenceLabel('保存等待', 'Save wait'), () => {
      const instruction = note.value.trim()
      if (!instruction) throw Error(sequenceLabel('请填写等待说明，或取消此等待', 'Enter a wait instruction or remove this wait.'))
      return update(instruction)
    }),
  ])
}
async function replace(rows, advanceName = false) {
  const data = rows.length ? await api('queue', rows) : []
  table(rows, data)
  if (advanceName) setPlanName(nextPlanName(), true)
  else refreshPlanName()
}
async function submit() {
  if (pendingScale) return
  const a = queue.slice()
  const draft = row()
  if (edit >= 0 && a[edit]?.waitBefore) draft.waitBefore = a[edit].waitBefore
  if (edit >= 0 && a[edit]?.delayBeforeS) draft.delayBeforeS = a[edit].delayBeforeS
  a[edit < 0 ? a.length : edit] = draft
  await replace(a, true)
  // Explicitly adding or updating this validated experiment is a confirmation;
  // opening/reordering an old sequence calls replace() alone and does not write.
  try {
    await rememberConfirmedPlan(draft)
    status(sequenceLabel('已保存实验并记住本次条件', 'Experiment saved and conditions remembered'))
  } catch (e) {
    status(sequenceLabel('实验已保存；未能记住本次条件：', 'Experiment saved; conditions could not be remembered: ') + e.message, true)
  }
}
function series() {
  const n = el('input', '')
  n.value = '3'
  const rates = el('input', '')
  rates.value = tech === 'tafel' ? '0.5,1,2,5,10' : '10,20,40,60,80,100'
  const scan = 'v' in fields() || 'slow' in fields()
  const use = select([['repeat', sequenceLabel('重复当前条件', 'Repeat current conditions')], ...(scan ? [['rates', sequenceLabel('不同扫速', 'Different scan rates')]] : [])])
  const input = line(sequenceLabel('重复次数', 'Repeats'), n),
    ratesLine = line(sequenceLabel('扫速 / mV s⁻¹', 'Scan rate / mV s⁻¹'), rates)
  ratesLine.hidden = true
  use.onchange = () => {
    input.hidden = use.value === 'rates'
    ratesLine.hidden = !input.hidden
  }
  dialog(sequenceLabel('批量加入序列', 'Add batch to sequence'), [
    line(sequenceLabel('方式', 'Mode'), use),
    input,
    ratesLine,
    btn(sequenceLabel('加入序列', 'Add to sequence'), async () => {
      const count = Number(n.value)
      if (use.value === 'repeat' && (!Number.isInteger(count) || count < 1 || count > 500))
        throw Error(sequenceLabel('重复次数限 1 至 500', 'Repeat count must be from 1 to 500'))
      const a =
        use.value === 'rates' ? rates.value.replaceAll('，', ',').split(',') : Array(count).fill(null)
      const auto = isAutomaticPlanName(), rows = []
      for (const [i, v] of a.entries()) {
        const r = row()
        if (v !== null) r.fields['v' in r.fields ? 'v' : 'slow'] = v.trim()
        r.name = auto ? nextPlanName(tech, rows) : r.name + '_' + (i + 1)
        rows.push(r)
      }
      await replace([...queue, ...rows], true)
      try {
        await rememberConfirmedPlan(rows[0])
        status(sequenceLabel('已加入实验序列并记住本次条件', 'Added to sequence and remembered conditions'))
      } catch (e) {
        status(sequenceLabel('序列已保存；未能记住本次条件：', 'Sequence saved; conditions could not be remembered: ') + e.message, true)
      }
      $('box').close()
    }),
  ])
}

// Update only visible, known table captions. Do not call table(), which
// resets editing state; sample names, wait instructions and plan values stay
// exactly as recorded.
function refreshSequenceLabels() {
  const tableNode = $('queue')
  if (!tableNode?.rows?.length) return
  const headers = [
    ['名称', 'Name'], ['方法', 'Method'], ['条件', 'Conditions'],
    ['时长', 'Duration'], ['操作', 'Actions'],
  ]
  Array.from(tableNode.rows[0].cells).forEach((cell, i) => {
    if (headers[i]) cell.textContent = sequenceLabel(...headers[i])
  })
  if (!queue.length && tableNode.rows[1]?.cells[0]) {
    tableNode.rows[1].cells[0].textContent = sequenceLabel('用「加入序列」依次添加实验。', 'Use Add to sequence to queue experiments.')
  }
  queue.forEach((r, i) => {
    const row = tableNode.rows[i + 1]
    if (!row || row.cells.length < 5) return
    const waiting = r.waitBefore?.trim()
    const brief = waiting && waiting.length > 20 ? waiting.slice(0, 20) + '…' : waiting
    const note = row.cells[2].dataset.planNote
    if (note !== undefined) {
      row.cells[2].textContent = note + (brief ? sequenceLabel(' · 人工等待：', ' · Manual wait: ') + brief : '')
      if (waiting) row.cells[2].title = note + sequenceLabel(' · 人工等待：', ' · Manual wait: ') + waiting
    }
    const [editButton, waitButton, removeButton] = row.cells[4].querySelectorAll('button')
    if (editButton) editButton.textContent = sequenceLabel('编辑', 'Edit')
    if (waitButton) {
      waitButton.textContent = waiting ? sequenceLabel('编辑等待', 'Edit wait') : sequenceLabel('人工等待', 'Manual wait')
      waitButton.title = sequenceLabel('在 ' + r.name + ' 运行前设置人工等待', 'Set a manual wait before ' + r.name)
      waitButton.setAttribute('aria-label', waitButton.title)
    }
    if (removeButton) removeButton.textContent = sequenceLabel('移除', 'Remove')
  })
  if ($('total')) text('total', sequenceTotal())
  if ($('enqueue')) text('enqueue', edit < 0 ? sequenceLabel('加入序列', 'Add to sequence') : sequenceLabel('保存修改', 'Save changes'))
}
