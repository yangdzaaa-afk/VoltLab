'use strict'
const trialbatchLabel = (zh, en) => typeof planLabel === 'function' ? planLabel(zh, en) : zh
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
    if (m === 'negative') return trialbatchLabel('Bode 负相位', 'Bode negative phase')
    if (m !== 'raw') return modeName(m)
    if (s.kind === 'Z') return 'Nyquist'
    if (['CP', 'PSA', 'BE'].includes(s.type)) return trialbatchLabel('曲线与阶段统计', 'Curve and phase statistics')
    if (['CA', 'CC', 'STEP', 'SSF'].includes(s.type)) return trialbatchLabel('曲线与分段响应', 'Curve and segment response')
    if (s.type === 'ECN') return trialbatchLabel('曲线与噪声统计', 'Curve and noise statistics')
    return trialbatchLabel('曲线与极值', 'Curve and extrema')
  }

  function invalid(errors, parent) {
    const list = box('batchGrid')
    for (const { index, message } of errors) {
      const name = (parent?.steps[index].sample ?? queue[index]?.name) || ''
      const row = box('trialInvalid', el('strong', index + 1 + '　' + name), el('span', message))
      if (!parent)
        row.append(
          btn(trialbatchLabel('修改条件', 'Edit conditions'), () => {
            $('box').close()
            openDesign(queue[index], index)
          }),
        )
      list.append(row)
    }
    dialog(trialbatchLabel('请先核对试读条件', 'Review trial conditions first'), [
      box(
        'batchPane',
        el('p', trialbatchLabel('尚未开始试读。以下项目需要调整，其他项会保留。', 'Trial not started. Adjust these items; other items are retained.')),
        list,
        box(
          'batchFoot',
          btn(trialbatchLabel('返回', 'Back'), () => (parent ? batches.details(parent.key) : $('box').close())),
        ),
      ),
    ])
  }

  async function open(parent = null, frameMode = false) {
    frameMode = frameMode || parent?.transport === 'memory-usb'
    if (active || checking || playing) return
    const rows = parent ? null : queue
    if (!parent && !rows.length) throw Error(trialbatchLabel('请先在左侧设置条件并加入实验序列', 'Set conditions on the left and add them to the experiment sequence.'))
    const first = parent?.title ?? rows[0].name
    const title = parent
      ? first
      : first.slice(0, 125) + (rows.length > 1 ? ' 等 ' + rows.length + ' 项' : '')
    const options = { ...Object.fromEntries(new FormData($('options'))), paper: paper() }
    checking = true
    const checkingText = el('p', trialbatchLabel('正在逐项核对模拟信号、通道和分析条件…', 'Checking simulated signals, channels and analysis conditions…'))
    dialog(trialbatchLabel('连续试读', 'Sequential trial'), [checkingText])
    let group
    try {
      group = await api('trialReview', { parent: parent?.key, rows, title, options, ...(frameMode ? {transport: 'memory-usb'} : {}) })
    } finally {
      checking = false
    }
    if (!$('box').open || !checkingText.isConnected) return
    if (group.errors) return invalid(group.errors, parent)

    const name = el('input', '')
    name.maxLength = 160
    name.id = 'trialTitle'
    name.value = title
    const speed = select([
      [5, trialbatchLabel('5 秒 / 项', '5 s / item')],
      [15, trialbatchLabel('15 秒 / 项', '15 s / item')],
      [30, trialbatchLabel('30 秒 / 项', '30 s / item')],
      [0, trialbatchLabel('快速完成', 'Complete quickly')],
    ])
    speed.id = 'trialSpeed'
    const labelled = (label, field) => {
      const tag = el('label', label)
      tag.append(field)
      return tag
    }
    const methods = []
    const list = box(
      'batchGrid',
      box(
        'trialItem batchHeader',
        ...[trialbatchLabel('实验名称', 'Experiment name'), trialbatchLabel('方法', 'Method'), trialbatchLabel('采样点', 'Sample points'), trialbatchLabel('通道', 'Channels'), trialbatchLabel('实时分析', 'Live analysis')].map((t) => el('b', t)),
      ),
    )
    let pending = 0
    for (const [i, s] of group.steps.entries()) {
      const done = s.state === 'complete'
      const mode = done
        ? el('span', trialbatchLabel('已完成 · 保留原记录', 'Complete · retain original record'))
        : select(s.choices.map((v) => [v, modeLabel(s, v)]))
      if (!done) {
        pending++
        mode.value = s.mode
        mode.setAttribute('aria-label', s.sample + trialbatchLabel(' 的实时分析', ' live analysis'))
      }
      methods.push(mode)
      const waiting = !done && s.waitBefore
      const entry = box(
        'trialItem',
        el(
          'strong',
          String(i + 1).padStart(2, '0') + '　' + s.sample + (waiting ? trialbatchLabel(' · 先等待人工确认', ' · Wait for manual confirmation first') : ''),
        ),
        el('span', s.type),
        el('span', s.count.toLocaleString()),
        el('span', trialbatchLabel(s.channels + ' 路', s.channels + ' channels')),
        mode,
      )
      entry.title =
        (waiting ? trialbatchLabel('人工等待：', 'Manual wait: ') + s.waitBefore + '　' : '') +
        s.labels.map((label, j) => label + '  ' + s.lengths[j].toLocaleString() + trialbatchLabel(' 点', ' points')).join('　')
      if (s.lengths.includes(1)) entry.children[3].textContent += trialbatchLabel(' · 含单点', ' · Contains single point')
      entry.classList.toggle('trialDone', done)
      list.append(entry)
    }
    const begin = btn(parent ? trialbatchLabel('继续 ' + pending + ' 项', 'Resume ' + pending + ' items') : trialbatchLabel('开始试读', 'Start trial'), async () => {
      if (active) return
      panel.inert = true
      try {
        await api('batchConfirm', {
          key: group.key,
          title: name.value.trim(),
          modes: methods.map((m) => m.value ?? null),
        })
        active = { key: group.key, seconds: +speed.value, total: group.steps.length }
        await next()
      } finally {
        panel.inert = false
      }
    })
    begin.id = 'startTrials'
    begin.className = 'primary'
    const panel = box(
      'batchPane trialPanel',
      box('batchTools', labelled(trialbatchLabel('组名', 'Group name'), name), labelled(trialbatchLabel('显示速度', 'Display speed'), speed)),
      list,
      box(
        'batchFoot',
        el('span', frameMode ? trialbatchLabel('内存驱动生成合成 USB 帧，不开真实端口。各项独立保存；停止或异常不自动运行下一项。', 'Synthetic USB frames, no physical port. Each step saves separately; stop or fault halts the queue.') : trialbatchLabel('仅使用模拟信号，全部通道自动保存。显示速度不改变采样条件。', 'Simulated signals only; all channels are saved automatically. Display speed does not change sampling conditions.')),
        btn(trialbatchLabel('返回', 'Back'), () => (parent ? batches.details(parent.key) : $('box').close())),
        begin,
      ),
    )
    dialog(frameMode ? trialbatchLabel('采集序列演练 · 离线', 'Acquisition rehearsal · offline') : parent ? trialbatchLabel('继续试读未完成项', 'Resume unfinished trials') : trialbatchLabel('连续试读', 'Sequential trial'), [panel])
  }

  function cleanupWait(owner) {
    owner?.waitingCleanup?.()
    if (owner) {
      owner.waiting = null
      owner.waitingCleanup = null
    }
  }

  function summarize(owner, state, fail = '', stop = false) {
    cleanupWait(owner)
    if (active !== owner) return
    const key = owner.key
    active = null
    $('batchNow').hidden = true
    const done = state.state === 'complete'
    const summary =
      (done ? trialbatchLabel('试读已归档', 'Trial archived') : trialbatchLabel('试读已停止', 'Trial stopped')) + trialbatchLabel(' · 完成 ' + state.done + ' / ' + state.total + ' 项', ' · Completed ' + state.done + ' / ' + state.total + ' items')
    text('live', summary)
    const results = btn(done ? trialbatchLabel('查看整组', 'View group') : trialbatchLabel('查看与续跑', 'View and resume'), () => batches.details(key))
    results.id = 'trialResults'
    results.className = 'recordShortcut'
    $('live').append(results)
    if (state.error || (!stop && fail)) issue(Error(state.error || fail))
    else
      status(
        done
          ? trialbatchLabel('已保存全部模拟曲线，可查看整组、导出 Excel 或多页 PDF', 'All simulated curves saved; view group or export Excel or multipage PDF.')
          : trialbatchLabel('已保留原记录，可从未完成的项目继续试读', 'Original records retained; resume unfinished trials.'),
      )
  }

  async function abort(error) {
    const key = active?.key
    cleanupWait(active)
    active = null
    $('batchNow').hidden = true
    if (key) await api('batchStop', { key }).catch(() => {})
    if (playing) freeze(false)
    if (key) await batches.details(key).catch(() => {})
    issue(error)
  }

  async function stopWaiting(owner) {
    if (active !== owner) return
    const body = document.body
    body.inert = true
    try {
      const state = await api('batchStop', { key: owner.key })
      summarize(owner, state, '', true)
    } catch (e) {
      await abort(e)
    } finally {
      body.inert = false
    }
  }

  function showWaiting(owner, waiting) {
    if (
      waiting.key !== owner.key ||
      !Number.isInteger(waiting.index) ||
      waiting.index < 0 ||
      waiting.index >= owner.total ||
      !waiting.token
    )
      throw Error(trialbatchLabel('人工等待身份不匹配，请重新核对序列', 'Manual wait identity mismatch; review the sequence again.'))
    cleanupWait(owner)
    owner.waiting = waiting
    const modal = $('box')
    const label = waiting.index + 1 + ' / ' + owner.total + '　' + waiting.sample
    const panel = box(
      'batchPane',
      el('strong', label),
      el('p', waiting.instruction),
      el(
        'p',
        trialbatchLabel('本项尚未开始。确认继续后才会启动模拟试读；停止或关闭此窗口不会启动下一项，已完成记录保持原样。', 'This item has not started. Only explicit confirmation starts the simulated trial. Stopping or closing this window does not start the next item; completed records remain unchanged.'),
      ),
    )
    const dismiss = () => {
      // Ignore a close event from a previous dialog if the current one is open.
      if (!modal.open && consume()) guard(() => stopWaiting(owner))
    }
    function consume() {
      if (active !== owner || owner.waiting !== waiting) return false
      panel.inert = true
      cleanupWait(owner)
      return true
    }
    // WebView2 can defer the close event while a window is hidden/minimized.
    // The open attribute still changes immediately, so both observations
    // consume the same gate once. A delayed event cannot stop a later gate.
    const closed = new MutationObserver(dismiss)
    owner.waitingCleanup = () => {
      modal.removeEventListener('close', dismiss)
      closed.disconnect()
    }
    const proceed = btn(trialbatchLabel('确认继续试读', 'Confirm and continue trial'), async () => {
      if (!consume()) return
      await next({ index: waiting.index, token: waiting.token })
    })
    proceed.className = 'primary'
    proceed.id = 'trialWaitContinue'
    const stop = btn(trialbatchLabel('停止序列', 'Stop sequence'), async () => {
      if (!consume()) return
      if (modal.open) modal.close()
      await stopWaiting(owner)
    })
    stop.id = 'trialWaitStop'
    panel.append(box('batchFoot', stop, proceed))
    dialog(trialbatchLabel('等待人工确认', 'Await manual confirmation'), [panel])
    modal.addEventListener('close', dismiss)
    closed.observe(modal, { attributes: true, attributeFilter: ['open'] })
    $('batchNow').hidden = false
    $('batchNow').title = label
    text('batchNow', trialbatchLabel('等待人工 · ', 'Manual wait · ') + label)
    text('live', trialbatchLabel('等待确认 · 本项尚未开始', 'Await confirmation · Item not started'))
    status(trialbatchLabel('人工等待 · ', 'Manual wait · ') + label)
    text('hint', trialbatchLabel('请确认后继续试读，或停止序列并保留此前记录。', 'Confirm to continue trial or stop the sequence and retain earlier records.'))
  }

  async function next(waitAck = null) {
    const owner = active
    if (!owner) return
    const { key, seconds, total } = owner
    try {
      const last = { files, view, ...payload() }
      const reply = await api('trialNext', { key, seconds, ...(waitAck ? { waitAck } : {}) })
      if (active !== owner) throw Error(trialbatchLabel('当前试读序列已变化', 'Current trial sequence changed'))
      if (reply.waiting) return showWaiting(owner, reply.waiting)
      const label = reply.index + 1 + ' / ' + total + '　' + reply.options.sample
      await signalInput.present(reply, last)
      $('batchNow').hidden = false
      $('batchNow').title = label
      text('batchNow', label)
      text('finish', trialbatchLabel('停止序列', 'Stop sequence'))
      status(trialbatchLabel('模拟试读 · ', 'Simulated trial · ') + label)
      text('hint', trialbatchLabel('全部通道自动保存。停止后可从序列记录重新试读未完成的项目。', 'All channels saved automatically. After stopping, resume unfinished items from sequence records.'))
    } catch (e) {
      await abort(e)
    }
  }

  async function finish(info, stop = false) {
    if (!active) return
    const owner = active
    const { key } = owner
    ++serial
    clearTimeout(timer)
    const fail = info?.error || info?.capture?.issue
    const root = document.body
    root.inert = true
    try {
      signalInput.finish(info)
      const state = await api(stop || fail ? 'batchStop' : 'batchFinish', { key })
      if (state.state === 'running') return await next()
      summarize(owner, state, fail, stop)
    } catch (e) {
      await abort(e)
    } finally {
      root.inert = false
    }
  }

  return {
    open,
    finish,
    modeLabel,
    get active() {
      return !!active
    },
  }
})()
