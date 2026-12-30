'use strict'

// Keep the original strings and scientific/state values unchanged.
const monitorLabel = (zh, en) => typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)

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
    button.title = monitorLabel('查看本次监测记录 · ', "View monitoring log · ") + feed.name
    button.classList.toggle('problem', !!feed.problem)
    button.textContent = feed.problem
      ? monitorLabel('监测提示 · 查看记录', "Monitoring notice · View log")
      : monitorLabel('新增 ', "Added ") +
        feed.files +
        monitorLabel(' 份', " files") +
        (feed.archive !== 'off' ? monitorLabel(' · 已存 ', " · Saved ") + feed.saved + monitorLabel(' 条记录', " records") : '') +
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
        ? feed.name + monitorLabel(' · 已读取 ', " · Read ") + feed.files + monitorLabel(' 个文件，', " files, ") + feed.channels + monitorLabel(' 条曲线', " traces")
        : monitorLabel('本次监测已停止', "Monitoring stopped")
      list.replaceChildren()
      for (const { time, message, batch } of log) {
        const entry = el('div', '')
        entry.append(el('small', time), el('span', message))
        if (batch) {
          entry.append(
            btn(monitorLabel('查看', "View"), () => {
              $('box').close()
              selectFiles([batch.first])
            }),
          )
        }
        list.append(entry)
      }
    }
    box.append(summary, list, el('small', monitorLabel('显示最近 100 条。点击查看可打开该文件的第一条曲线。', "Showing the last 100 entries. View opens the first trace in the file.")))
    box.update = update
    update()
    dialog(monitorLabel('目录监测记录', "Folder monitoring log"), [box])
  }

  function options() {
    const viewMode = select([
      ['overlay', monitorLabel('叠加同方法、同通道', "Overlay same method and channel")],
      ['latest', monitorLabel('跟随最新文件', "Follow newest file")],
      ['keep', monitorLabel('只加入列表，保留当前图', "List only; keep current plot")],
    ])
    const history = select([
      ['raw', monitorLabel('原始曲线与当前条件', "Raw traces and current conditions")],
      ['autopeak', monitorLabel('当前条件与自动寻峰', "Current conditions and automatic peak detection")],
      ['off', monitorLabel('只导入，不写入历史', "Import only; do not save to history")],
    ])
    viewMode.id = 'monitorView'
    history.id = 'monitorSave'
    if ($('mode').value === 'autopeak') history.value = 'autopeak'
    const note = el('p', '')
    const description = el('p', '')
    const go = btn(monitorLabel('选择文件夹并开始…', "Choose folder and start…"), async () => {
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
        logEntry(monitorLabel('开始监测 ', "Monitoring started: ") + name + monitorLabel(' · 只读取新增和更新的 BIN', " · Read new and updated BIN files only"))
        watching = true
        text('watch', monitorLabel('停止监测', "Stop monitoring"))
        desk.decorate($('watch'))
        text('live', monitorLabel('监测已保存的 BIN · ', "Monitoring saved BIN files · ") + name)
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
          ? monitorLabel('按当前曲线的实验方法和通道叠加。其他数据留在列表，随时可以切换。', "Overlay traces of the same method and channel as the current trace. Other data remain in the list.")
          : viewMode.value === 'latest'
            ? monitorLabel('自动显示最新文件的第一条曲线。所有通道都加入列表。', "Automatically display the first trace in the newest file. All channels are added to the list.")
            : monitorLabel('保留正在查看的曲线和缩放范围。可从监测记录打开新文件。', "Keep the current trace and zoom range. Open new files from the monitoring log.")
      description.textContent =
        history.value === 'off'
          ? monitorLabel('需要留存时，点击“保存分析到历史记录”。', "To retain an analysis, choose “Save analysis to history”.")
          : monitorLabel('每次导入时使用当时的参比、pH、温度、面积和电流方向。按坐标类型分组保存到本机历史。', "Each import uses the current reference, pH, temperature, area and current direction. Records are saved locally by axis type. ") +
            (history.value === 'autopeak'
              ? monitorLabel('可寻峰的曲线使用当前寻峰参数，其余保存原始曲线。', "Use current peak settings where applicable; otherwise save the raw traces.")
              : monitorLabel('保留原始点，不套用已有样品的基线或拟合。', "Retain raw points without applying another sample’s baseline or fit."))
    }
    viewMode.onchange = history.onchange = explain
    explain()
    dialog(monitorLabel('监测 BIN 目录', "Monitor BIN folder"), [
      el('p', monitorLabel('只读启动后新增或更新、且已稳定的 BIN。原厂未保存的屏幕曲线无法通过目录获取。', "Read only stable BIN files added or updated after monitoring starts. Unsaved traces in the vendor program cannot be retrieved from the folder.")),
      line(monitorLabel('收到新文件', "On new file"), viewMode),
      note,
      line(monitorLabel('自动保存', "Auto-save"), history),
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
      let entry = b.file + ' · ' + b.count + monitorLabel(' 条曲线', " traces")
      if (b.saved.length) entry += monitorLabel(' · 已存 ', " · Saved ") + b.saved.length + monitorLabel(' 条记录', " records")
      if (analyzed.length) entry += ' · ' + peaks + monitorLabel(' 个峰', " peaks")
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
          monitorLabel('已选 ', "Selected ") +
            chosen.length +
            ' / ' +
            files.length +
            monitorLabel(' 条', " traces") +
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
        logEntry(monitorLabel('已恢复监测', "Monitoring resumed"))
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
      logEntry(monitorLabel('监测已停止', "Monitoring stopped"))
      active = null
    }
    watching = false
    $('watchLog').hidden = true
    text('watch', monitorLabel('监测 BIN 目录', "Monitor BIN folder"))
    desk.decorate($('watch'))
    text('live', monitorLabel('未开始采集', "Acquisition not started"))
  }
  function refreshLanguage() {
    // Preserve the current monitor feed, pending API, file selection and log.
    if (!$('watch') || typeof desk === 'undefined') return
    if (active && watching) {
      text('watch', monitorLabel('停止监测', 'Stop monitoring'))
      desk.decorate($('watch'))
      text('live', monitorLabel('监测已保存的 BIN · ', 'Monitoring saved BIN files · ') + active.name)
      if ($('watchLog')) notice(active)
      // Log entries are evidence as displayed when received; keep them intact.
      $('monitorLog')?.update()
    } else {
      text('watch', monitorLabel('监测 BIN 目录', 'Monitor BIN folder'))
      desk.decorate($('watch'))
    }
  }
  return { show, poll, end, refreshLanguage, toggle: () => (watching ? end() : options()) }
})()

async function stop() {
  await folderMonitor.end()
}

async function tick() {
  await folderMonitor.poll()
}
