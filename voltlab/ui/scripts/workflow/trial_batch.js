'use strict'
const trialQueue = (() => {
  let active = null
  let checking = false

  function box(cls, ...children) {
    const d = el('div', '')
    d.className = cls
    d.append(...children)
    return d
  }

  function modeLabel(s, m) {
    if (m === 'negative') return 'Bode 负相位'
    if (m !== 'raw') return modeName(m)
    if (s.kind === 'Z') return 'Nyquist'
    if (['CP', 'PSA', 'BE'].includes(s.type)) return '曲线与阶段统计'
    if (['CA', 'CC', 'STEP', 'SSF'].includes(s.type)) return '曲线与分段响应'
    if (s.type === 'ECN') return '曲线与噪声统计'
    return '曲线与极值'
  }

  function invalid(errors, parent) {
    const list = box('batchGrid')
    for (const { index, message } of errors) {
      const name = (parent?.steps[index].sample ?? queue[index]?.name) || ''
      const row = box('trialInvalid', el('strong', index + 1 + '　' + name), el('span', message))
      if (!parent) row.append(btn('修改条件', () => {
        $('box').close()
        openDesign(queue[index], index)
      }))
      list.append(row)
    }
    dialog('请先核对试读条件', [box('batchPane',
      el('p', '尚未开始试读。以下项目需要调整，其他项会保留。'), list,
      box('batchFoot', btn('返回', () => parent ? batches.details(parent.key) : $('box').close())))])
  }

  async function open(parent = null) {
    if (active || checking || playing) return
    const rows = parent ? null : queue
    if (!parent && !rows.length) throw Error('请先在左侧设置条件并加入实验序列')
    const first = parent?.title ?? rows[0].name
    const title = parent ? first : first.slice(0, 125) + (rows.length > 1 ? ' 等 ' + rows.length + ' 项' : '')
    const options = { ...Object.fromEntries(new FormData($('options'))), paper: paper() }
    checking = true
    const checkingText = el('p', '正在逐项核对模拟信号、通道和分析条件…')
    dialog('连续试读', [checkingText])
    let group
    try {
      group = await api('trialReview', { parent: parent?.key, rows, title, options })
    } finally {
      checking = false
    }
    if (!$('box').open || !checkingText.isConnected) return
    if (group.errors) return invalid(group.errors, parent)

    const name = el('input', '')
    name.maxLength = 160
    name.id = 'trialTitle'
    name.value = title
    const speed = select([[5, '5 秒 / 项'], [15, '15 秒 / 项'], [30, '30 秒 / 项'], [0, '快速完成']])
    speed.id = 'trialSpeed'
    const labelled = (label, field) => {
      const tag = el('label', label)
      tag.append(field)
      return tag
    }
    const methods = []
    const list = box('batchGrid', box('trialItem batchHeader',
      ...['实验名称', '方法', '采样点', '通道', '实时分析'].map((t) => el('b', t))))
    let pending = 0
    for (const [i, s] of group.steps.entries()) {
      const done = s.state === 'complete'
      const mode = done ? el('span', '已完成 · 保留原记录')
        : select(s.choices.map((v) => [v, modeLabel(s, v)]))
      if (!done) {
        pending++
        mode.value = s.mode
        mode.setAttribute('aria-label', s.sample + ' 的实时分析')
      }
      methods.push(mode)
      const entry = box('trialItem', el('strong', String(i + 1).padStart(2, '0') + '　' + s.sample),
        el('span', s.type), el('span', s.count.toLocaleString()), el('span', s.channels + ' 路'), mode)
      entry.title = s.labels.map((label, j) => label + '  ' + s.lengths[j].toLocaleString() + ' 点').join('　')
      if (s.lengths.includes(1)) entry.children[3].textContent += ' · 含单点'
      entry.classList.toggle('trialDone', done)
      list.append(entry)
    }
    const begin = btn(parent ? '继续 ' + pending + ' 项' : '开始试读', async () => {
      if (active) return
      panel.inert = true
      try {
        await api('batchConfirm', {
          key: group.key, title: name.value.trim(), modes: methods.map((m) => m.value ?? null),
        })
        active = { key: group.key, seconds: +speed.value, total: group.steps.length }
        await next()
      } finally {
        panel.inert = false
      }
    })
    begin.id = 'startTrials'
    begin.className = 'primary'
    const panel = box('batchPane trialPanel',
      box('batchTools', labelled('组名', name), labelled('显示速度', speed)),
      list,
      box('batchFoot', el('span', '仅使用模拟信号，全部通道自动保存。显示速度不改变采样条件。'),
        btn('返回', () => parent ? batches.details(parent.key) : $('box').close()), begin))
    dialog(parent ? '继续试读未完成项' : '连续试读', [panel])
  }

  async function abort(error) {
    const key = active?.key
    active = null
    $('batchNow').hidden = true
    if (key) await api('batchStop', { key }).catch(() => {})
    if (playing) freeze(false)
    if (key) await batches.details(key).catch(() => {})
    issue(error)
  }

  async function next() {
    const { key, seconds, total } = active
    try {
      const last = { files, view, ...payload() }
      const reply = await api('trialNext', { key, seconds })
      const label = (reply.index + 1) + ' / ' + total + '　' + reply.options.sample
      await signalInput.present(reply, last)
      $('batchNow').hidden = false
      $('batchNow').title = label
      text('batchNow', label)
      text('finish', '停止序列')
      status('模拟试读 · ' + label)
      text('hint', '全部通道自动保存。停止后可从序列记录重新试读未完成的项目。')
    } catch (e) {
      await abort(e)
    }
  }

  async function finish(info, stop = false) {
    if (!active) return
    const { key } = active
    ++serial
    clearTimeout(timer)
    const fail = info?.error || info?.capture?.issue
    const root = document.body
    root.inert = true
    try {
      signalInput.finish(info)
      const state = await api(stop || fail ? 'batchStop' : 'batchFinish', { key })
      if (state.state === 'running') return await next()
      active = null
      $('batchNow').hidden = true
      const done = state.state === 'complete'
      const summary = (done ? '试读已归档' : '试读已停止') + ' · 完成 ' + state.done + ' / ' + state.total + ' 项'
      text('live', summary)
      const results = btn(done ? '查看整组' : '查看与续跑', () => batches.details(key))
      results.id = 'trialResults'
      results.className = 'recordShortcut'
      $('live').append(results)
      if (state.error || (!stop && fail)) issue(Error(state.error || fail))
      else status(done ? '已保存全部模拟曲线，可查看整组、导出 Excel 或多页 PDF' : '已保留原记录，可从未完成的项目继续试读')
    } catch (e) {
      await abort(e)
    } finally {
      root.inert = false
    }
  }

  return { open, finish, modeLabel, get active() { return !!active } }
})()
