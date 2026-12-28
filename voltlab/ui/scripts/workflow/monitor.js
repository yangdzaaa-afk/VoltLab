'use strict'

const folderMonitor = (() => {
  let active = null
  let pending = null
  let log = []

  const settings = () => ({
    ...Object.fromEntries(new FormData($('options'))),
    area: $('area').value,
    ref: ref(),
  })

  function notice(feed) {
    const button = $('watchLog')
    button.hidden = false
    button.title = '查看本次监测记录 · ' + feed.name
    button.classList.toggle('problem', !!feed.problem)
    button.textContent = feed.problem
      ? '监测提示 · 查看记录'
      : '新增 ' +
        feed.files +
        ' 份' +
        (feed.archive !== 'off' ? ' · 已存 ' + feed.saved + ' 条记录' : '') +
        ' ›'
  }

  function logEntry(message, batch = null) {
    log.unshift({ time: new Date().toLocaleTimeString('zh-CN', { hour12: false }), message, batch })
    if (log.length > 100) log.pop()
  }

  function show() {
    const box = el('div', '')
    box.id = 'monitorLog'
    const list = el('div', '')
    const summary = el('p', '')
    const update = () => {
      const feed = active
      summary.textContent = feed
        ? feed.name + ' · 已读取 ' + feed.files + ' 个文件，' + feed.channels + ' 条曲线'
        : '本次监测已停止'
      list.replaceChildren()
      for (const { time, message, batch } of log) {
        const entry = el('div', '')
        entry.append(el('small', time), el('span', message))
        if (batch) {
          entry.append(
            btn('查看', () => {
              $('box').close()
              selectFiles([batch.first])
            }),
          )
        }
        list.append(entry)
      }
    }
    box.append(summary, list, el('small', '显示最近 100 条。点击查看可打开该文件的第一条曲线。'))
    box.update = update
    update()
    dialog('目录监测记录', [box])
  }

  function options() {
    const viewMode = select([
      ['overlay', '叠加同方法、同通道'],
      ['latest', '跟随最新文件'],
      ['keep', '只加入列表，保留当前图'],
    ])
    const history = select([
      ['raw', '原始曲线与当前条件'],
      ['autopeak', '当前条件与自动寻峰'],
      ['off', '只导入，不写入历史'],
    ])
    viewMode.id = 'monitorView'
    history.id = 'monitorSave'
    if ($('mode').value === 'autopeak') history.value = 'autopeak'
    const note = el('p', '')
    const description = el('p', '')
    const go = btn('选择文件夹并开始…', async () => {
      go.disabled = true
      try {
        const name = await api('watch', { archive: history.value, options: settings() })
        if (!name) return
        log = []
        active = {
          name,
          archive: history.value,
          view: viewMode.value,
          files: 0,
          channels: 0,
          saved: 0,
          problem: '',
        }
        logEntry('开始监测 ' + name + ' · 只读取新增和更新的 BIN')
        watching = true
        text('watch', '停止监测')
        desk.decorate($('watch'))
        text('live', '监测已保存的 BIN · ' + name)
        notice(active)
        $('box').close()
        if (view !== 'curve') switchView('curve')
      } finally {
        go.disabled = false
      }
    })
    go.id = 'startMonitor'
    go.className = 'primary'
    function explain() {
      note.textContent =
        viewMode.value === 'overlay'
          ? '按当前曲线的实验方法和通道叠加。其他数据留在列表，随时可以切换。'
          : viewMode.value === 'latest'
            ? '自动显示最新文件的第一条曲线。所有通道都加入列表。'
            : '保留正在查看的曲线和缩放范围。可从监测记录打开新文件。'
      description.textContent =
        history.value === 'off'
          ? '需要留存时，点击“保存分析到历史记录”。'
          : '每次导入时使用当时的参比、pH、温度、面积和电流方向。按坐标类型分组保存到本机历史。' +
            (history.value === 'autopeak'
              ? '可寻峰的曲线使用当前寻峰参数，其余保存原始曲线。'
              : '保留原始点，不套用已有样品的基线或拟合。')
    }
    viewMode.onchange = history.onchange = explain
    explain()
    dialog('监测 BIN 目录', [
      el('p', '只读启动后新增或更新、且已稳定的 BIN。原厂未保存的屏幕曲线无法通过目录获取。'),
      line('收到新文件', viewMode),
      note,
      line('自动保存', history),
      description,
      go,
    ])
  }

  const channel = (name) =>
    name.toLowerCase().includes('.bin')
      ? name.slice(name.toLowerCase().lastIndexOf('.bin') + 4)
      : name.split(' · ').slice(1).join(' · ')

  function nextSelection(feed, list, batches) {
    const current = checked()
    if (feed.view === 'keep' || view !== 'curve' || document.querySelector('dialog[open]')) return null
    if ($('filter').value || $('limit').value !== '100' || playing) return null
    if (hand.busy() || plotNav.busy() || chartNotes.dragging()) return null
    if (document.activeElement?.matches('input,textarea,select,[contenteditable=true]')) return null
    if (
      current.length &&
      (linked || activeSteps().length || !['raw', 'autopeak'].includes($('mode').value))
    )
      return null
    const recent = batches.at(-1)
    if (feed.view === 'latest') return [recent.first]
    const first = list[current[0] ?? recent.first]
    const same = (row) =>
      row[1] === first[1] && row[4] === first[4] && channel(row[0]) === channel(first[0])
    if (current.some((id) => !same(list[id]))) return null
    const picked = []
    for (const b of batches) {
      for (let i = b.first; i < b.first + b.count; i++) {
        if (same(list[i])) picked.push(i)
      }
    }
    return picked.length ? [...current, ...picked] : null
  }

  function receive(feed, result) {
    feed.interrupted = false
    const { files: list, batches, errors } = result
    for (const b of batches) {
      feed.files++
      feed.channels += b.count
      feed.saved += b.saved.length
      const analyzed = b.saved.filter((row) => row.peaks !== null)
      const peaks = analyzed.reduce((sum, row) => sum + row.peaks, 0)
      let entry = b.file + ' · ' + b.count + ' 条曲线'
      if (b.saved.length) entry += ' · 已存 ' + b.saved.length + ' 条记录'
      if (analyzed.length) entry += ' · ' + peaks + ' 个峰'
      logEntry(entry, b)
    }
    for (const error of errors) logEntry(error)
    feed.problem = errors.join('\n')
    notice(feed)
    $('monitorLog')?.update()
    if (batches.length) {
      const ids = nextSelection(feed, list, batches)
      if (ids) {
        if (
          feed.archive === 'autopeak' &&
          batches.some((b) => b.saved.some((row) => row.kind === list[ids[0]][1] && row.peaks !== null))
        ) {
          $('mode').value = 'autopeak'
        }
        drawFiles(list, ids, errors)
      } else {
        const from = files.length
        if (!from) $('files').replaceChildren()
        files = list
        for (let i = from; i < files.length; i++) addTraceLine(files[i], i, false)
        $('filter').oninput()
        const chosen = checked()
        text(
          'selected',
          '已选 ' +
            chosen.length +
            ' / ' +
            files.length +
            ' 条' +
            (activeKind ? '　' + types[activeKind] : ''),
        )
        $('clear').disabled = false
        text('errors', feed.problem)
      }
    } else text('errors', feed.problem)
    if (errors.length) status(errors.join(' / '), true)
  }

  async function poll() {
    if (!watching || pending || !active) return
    const feed = active
    pending = api('tick', { options: settings() })
    try {
      const data = await pending
      if (active !== feed) return
      if (data) receive(feed, data)
      else if (feed.interrupted) {
        feed.interrupted = false
        feed.problem = ''
        logEntry('已恢复监测')
        text('errors', '')
        notice(feed)
        $('monitorLog')?.update()
      }
    } catch (err) {
      if (active === feed && feed.problem !== err.message) {
        feed.problem = err.message
        feed.interrupted = true
        text('errors', err.message)
        logEntry(err.message)
        notice(feed)
        $('monitorLog')?.update()
      }
    } finally {
      pending = null
    }
  }

  async function end() {
    if (watching) {
      await api('stop')
      logEntry('监测已停止')
      active = null
    }
    watching = false
    $('watchLog').hidden = true
    text('watch', '监测 BIN 目录')
    desk.decorate($('watch'))
    text('live', '仪器采集未接通')
  }
  return { show, poll, end, toggle: () => (watching ? end() : options()) }
})()

async function stop() {
  await folderMonitor.end()
}

async function tick() {
  await folderMonitor.poll()
}
