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
    for (const t of [
      r.name,
      code(r.tech),
      info[i].note,
      (info[i].stopCondition?.timeLimitS != null ? '≤ ' : '') + time(info[i].duration),
    ])
      tr.insertCell().textContent = t
    const ops = tr.insertCell()
    ops.append(
      btn('编辑', () => openDesign(r, i)),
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
async function replace(rows) {
  const data = rows.length ? await api('queue', rows) : []
  table(rows, data)
  $('name').value = code(tech) + '_' + String(queue.length + 1).padStart(2, '0')
}
async function submit() {
  if (pendingScale) return
  const a = queue.slice()
  a[edit < 0 ? a.length : edit] = row()
  await replace(a)
  status('已保存实验条件和参比设置')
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
      $('box').close()
    }),
  ])
}
