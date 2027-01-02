'use strict'

const projectMenu = (() => {
  const panel = $('projectMenu'),
    trigger = $('project')
  let baseline,
    dirty = false,
    busy = false,
    timer,
    syncId = 0,
    generation = 0
  let label = '未命名项目',
    historyAnalysis = false
  // A different file may have exactly the same name, point count and settings.
  // Clearing the library invalidates its identity even if the selection is reconstructed.
  function cleared() {
    generation++
    check()
  }
  const stamp = (state) => generation + ':' + JSON.stringify(state)
  function close(focus = false) {
    panel.hidden = true
    trigger.setAttribute('aria-expanded', 'false')
    if (focus) trigger.focus()
  }
  function summary() {
    text('projectName', label)
    $('projectName').title = label
    text(
      'projectSummary',
      queue.length + ' 项实验　' + files.length + ' 条曲线' + (dirty ? '　有更改' : ''),
    )
    $('projectSave').disabled = playing || busy || pendingScale
    for (const id of ['bring', 'importMacro']) {
      const control = $(id)
      if (control) control.disabled = playing || busy || pendingScale || (historyAnalysis && id === 'importMacro')
    }
    text(
      'projectHint',
      playing
        ? '运行中可用“标记当前时刻”保存分析。'
        : historyAnalysis
          ? '此窗口仅用于历史分析，不连接仪器；关闭窗口不影响正在进行的采集。'
          : '项目包含当前草稿、实验序列、全部数据和处理设置。打开时使用独立窗口。',
    )
    trigger.classList.toggle('changed', dirty)
  }
  async function update() {
    if (baseline === undefined || busy) return
    const changed = playing || stamp(projectState.snapshot()) !== baseline
    if (changed === dirty) return
    dirty = changed
    summary()
    const seq = ++syncId
    try {
      await api('projectChanged', changed)
    } catch (e) {
      if (syncId === seq) dirty = !changed
      throw e
    }
  }
  function check() {
    if (baseline === undefined) return
    clearTimeout(timer)
    timer = setTimeout(() => guard(update), 90)
  }
  async function save() {
    if (playing) throw Error('运行结束后可另存项目。当前分析可用“标记当前时刻”保存。')
    if (pendingScale) throw Error('正在换算电位，请稍后保存')
    const state = projectState.snapshot(),
      encoded = stamp(state)
    const result = await api('projectSave', state)
    if (!result) return
    label = result.name
    baseline = encoded
    dirty = false
    summary()
    status('项目已保存　' + result.plans + ' 项实验　' + result.count + ' 条曲线　' + result.path)
  }
  async function action(fn) {
    close()
    if (busy) return
    busy = true
    try {
      await fn()
    } finally {
      busy = false
      summary()
      check()
    }
  }
  function first() {
    panel.querySelector('button:enabled')?.focus()
  }
  async function open(keyboard = false) {
    if (!panel.hidden) return close(true)
    if (busy) return
    const anchor = trigger.getBoundingClientRect()
    panel.style.left = Math.round(anchor.left) + 'px'
    panel.style.top = Math.round(anchor.bottom + 7) + 'px'
    trigger.setAttribute('aria-expanded', 'true')
    $('projectList').replaceChildren()
    $('projectList').hidden = true
    summary()
    panel.hidden = false
    if (keyboard) first()
    const all = await api('projectWindows')
    if (panel.hidden) return
    const owner = all.find((w) => w.active)
    if (owner) label = owner.name
    summary()
    if (all.length < 2) return
    const list = $('projectList')
    list.append(el('small', '切换窗口'))
    for (const w of all) {
      const button = btn(w.key + '　' + w.name + (w.changed ? ' *' : ''), () =>
        action(() => api('projectSwitch', w.key)),
      )
      button.title = button.textContent
      button.disabled = w.active
      list.append(button)
    }
    list.hidden = false
  }
  function keys(e) {
    if (e.defaultPrevented || e.isComposing || document.querySelector('dialog[open]')) return
    if (!panel.hidden && ['Escape', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) {
      e.preventDefault()
      e.stopImmediatePropagation()
      if (e.key === 'Escape') return close(true)
      const buttons = [...panel.querySelectorAll('button:enabled')]
      if (e.key === 'Home') return first()
      if (e.key === 'End') return buttons.at(-1).focus()
      const i = buttons.indexOf(document.activeElement)
      buttons[(i + (e.key === 'ArrowUp' ? -1 : 1) + buttons.length) % buttons.length].focus()
      return
    }
    if (!e.ctrlKey || e.altKey) return
    const fn = e.shiftKey
      ? e.key.toLowerCase() === 'o'
        ? () => api('projectOpen')
        : null
      : {
          n: () => api('projectNew'),
          s: save,
          pagedown: () => api('projectCycle', 1),
          pageup: () => api('projectCycle', -1),
        }[e.key.toLowerCase()]
    if (!fn) return
    e.preventDefault()
    e.stopImmediatePropagation()
    guard(() => action(fn))
  }
  async function start() {
    const opened = await api('projectBoot')
    if (opened?.problem) {
      switchView('wave')
      dialog(opened.recordError ? '无法打开实验记录' : '无法打开文件', [el('p', opened.problem)])
    } else if (opened?.signals) {
      label = opened.name
      showImported(opened.signals, opened.errors)
    } else if (opened?.record) {
      label = opened.name
      if (opened.record.single) switchView('wave')
      showVlt(opened.record, opened.item)
    } else if (opened?.historyAnalysis) {
      historyAnalysis = true
      label = opened.name
      document.body.classList.add('historyAnalysis')
      switchView('curve')
    } else if (opened) {
      label = opened.name
      projectState.restore(opened)
    } else switchView('wave')
    baseline = stamp(projectState.snapshot())
    trigger.onclick = (e) => guard(() => open(!e.detail))
    trigger.onkeydown = (e) => {
      if (e.key === 'ArrowDown' && panel.hidden) {
        e.preventDefault()
        guard(() => open(true))
      }
    }
    panel.addEventListener('click', event => {
      if (event.target.closest?.('#bring,#importMacro')) close()
    }, true)
    bind('projectSave', () => action(save))
    bind('projectOpen', () => action(() => api('projectOpen')))
    bind('projectNew', () => action(() => api('projectNew')))
    document.addEventListener('keydown', keys, true)
    for (const type of ['pointerdown', 'focusin']) {
      document.addEventListener(
        type,
        (e) => {
          if (!panel.hidden && !trigger.contains(e.target) && !panel.contains(e.target)) close()
        },
        true,
      )
    }
    if (historyAnalysis) await historyList()
  }
  return { start, check, cleared }
})()
