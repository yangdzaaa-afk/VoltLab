'use strict'
const batches = (() => {
  let active = null
  const stateName = (k) =>
    ({
      complete: '完成',
      stopped: '中止',
      incomplete: '部分记录',
      missing: '缺少文件',
      pending: '待处理',
      error: '异常',
      recording: '记录中',
      unavailable: '无法读取',
    })[k] || k
  const node = (className, ...kids) => {
    const e = el('div', '')
    e.className = className
    e.append(...kids)
    return e
  }
  const field = (label, n) => {
    const wrap = el('label', label)
    wrap.append(n)
    return wrap
  }
  const input = (value, id, placeholder = '') => {
    const n = el('input', '')
    n.value = value ?? ''
    n.maxLength = 160
    n.placeholder = placeholder
    if (id) n.id = id
    return n
  }
  const action = (title, fn, id) => {
    const b = btn(title, fn)
    b.className = 'primary'
    b.id = id
    return b
  }
  const show = (title, ...kids) => dialog(title, [node('batchPane', ...kids)])
  const who = (i, n) => String(i + 1).padStart(2, '0') + ' / ' + String(n).padStart(2, '0')
  const info = (title, text) => node('batchNote', el('strong', title), el('span', text))
  const timeLabel = (r) =>
    r?.kind === 'total' ? '实测偏移 ' + r.offset + ' V' : r ? 'pH ' + r.ph + ' · ' + r.temp + ' °C' : ''
  const modeTitle = (m) =>
    ({
      rp: '极化电阻',
      wave: '半对数图',
      negative: 'Bode 负相位',
      window: '区间统计',
      raw: '曲线与极值',
    })[m] || modeName(m)
  function methodDescription(s) {
    const g = s.graph
    if (s.channels) return trialQueue.modeLabel(s, s.mode)
    if (s.kind === 'Z' && s.mode === 'raw') return 'Nyquist'
    if (s.mode !== 'special' || !g) return modeTitle(s.mode)
    const summary = modeTitle(g.graphKind) + ' · 第 ' + g.graphSegment + ' 段'
    if (g.graphKind === 'rp')
      return (
        summary +
        ' · ' +
        (g.graphCenter !== '' ? g.graphCenter + ' V vs RHE' : '自动过零') +
        ' · ' +
        g.graphWidth +
        ' mV' +
        (s.area ? ' · ' + s.area + ' cm²' : '')
      )
    return (
      summary +
      (g.graphLow !== '' ? ' · ' + g.graphLow + ' ～ ' + g.graphHigh + ' V vs RHE' : ' · 全段搜索')
    )
  }
  const nameOf = (i) =>
    files[i]
      ? [files[i][0], files[i][3] ? files[i][3] + ' mV/s' : null, files[i][2].toLocaleString() + ' 点']
          .filter(Boolean)
          .join('　')
      : ''
  function attach() {
    bind('matchQueue', () => open(true))
    bind('trialQueue', () => trialQueue.open())
    bind('batchFiles', () => open(false))
    bind('batchHistory', history)
  }
  async function open(planned = true, resume = null) {
    if (active || playing) return
    const rows = resume?.rows ?? (planned ? queue : [])
    if (!files.length || (!rows.length && !resume && planned)) {
      const msg = rows.length
        ? '已编排 ' + rows.length + ' 项实验。导入已保存的实验文件来核对条件、逐项回放并自动归档。'
        : '先导入已有文件，或在左侧设置好实验后加入序列。'
      const nodes = [info('离线回放', msg)]
      if (rows.length || !files.length)
        nodes.push(
          action(
            '导入数据',
            async () => {
              await importFiles()
              if (files.length)
                await open(planned, resume?.key ? await api('batchResume', { key: resume.key }) : resume)
            },
            'batchImport',
          ),
        )
      if (files.length) nodes.push(action('直接分析所选数据', () => open(false), 'batchOnly'))
      nodes.push(btn('已归档的序列', history))
      dialog('实验序列', nodes)
      return
    }
    const ids = checked()
    if (!rows.length && !resume && !ids.length) throw Error('请在左侧先勾选曲线')
    const hints = await api('batchSuggest', { rows })
    const bindings =
      resume?.bindings ??
      (rows.length
        ? hints.choices.map((r, i) => ({ id: r.selected, sample: rows[i].name, reason: r.reason }))
        : ids.map((id) => ({ id, sample: files[id][0].split(' · ')[0] })))
    const now = new Date()
    const title = resume
      ? resume.title + ' · 续'
      : (rows[0]?.name || '样品') +
        '　' +
        now.toLocaleDateString('zh-CN') +
        ' ' +
        now.toTimeString().slice(0, 5)
    const defaults = {
      ref: ref(),
      area: $('area').value,
      paper: view === 'curve' ? paper() : styles.curve || {},
      recipe: activeSteps(),
    }
    editBindings({ rows, hints, bindings, defaults, title, seconds: '10', parent: resume?.key })
  }
  function editBindings(state) {
    const { rows, hints, bindings, defaults } = state
    const title = input(state.title, 'batchTitle', '组名')
    title.oninput = () => (state.title = title.value)
    const mode = select([
      ['raw', '曲线与极值'],
      ['autopeak', '自动寻峰'],
      ['eis', '快速 RC 拟合'],
      ['bode', 'Bode 幅值'],
      ['chargeTime', '累积电量'],
      ['currentRatio', '电流比'],
      ['corrosion', '腐蚀分析'],
      ['rp', '极化电阻'],
      ['wave', '半对数图'],
    ])
    mode.id = 'batchDefault'
    mode.value = state.lastMode || 'raw'
    function setAll() {
      state.lastMode = mode.value
      for (const b of bindings)
        if (b.id != null && hints.modes[b.id].includes(mode.value)) b.mode = mode.value
      editBindings(state)
    }
    const tools = node(
      'batchTools',
      field('记录组名', title),
      field('统一分析', mode),
      btn('应用到兼容项', setAll),
    )
    if (rows.length) {
      tools.append(
        btn('按导入顺序配对', async () => {
          const match = await api('batchSuggest', { rows, order: true })
          bindings.forEach((b, i) => {
            b.id = match.choices[i].selected
            b.reason = match.choices[i].reason
          })
          editBindings(state)
        }),
      )
    }
    const grid = node('batchGrid')
    grid.append(
      node(
        'batchRow batchHeader',
        ...['步骤与样品', '来源与通道', '分析方法', '导入标度与电流'].map((t) => el('b', t)),
      ),
    )
    bindings.forEach((b, i) => {
      const plan = rows[i]
      const ids = hints.choices[i]?.ids ?? files.map((_, k) => k)
      const sample = input(b.sample, null, '样品名称')
      sample.setAttribute('aria-label', '第 ' + (i + 1) + ' 项样品')
      sample.oninput = () => (b.sample = sample.value)
      const source = select([['', '请选择数据'], ...ids.map((k) => [k, nameOf(k)])])
      source.className = 'batchSource'
      source.value = b.id ?? ''
      source.title = b.id == null ? '' : nameOf(b.id)
      const analysis = select([])
      analysis.className = 'batchMode'
      const how = el('small', '')
      const scale = select([
        ['raw', '参比 → RHE'],
        ['rhe', '已是 RHE'],
        ['original', '原始电位'],
      ])
      scale.value = b.basis ?? 'raw'
      const sign = select([
        ['record', '按记录'],
        ['cathodic', '还原为正'],
        ['anodic', '氧化为正'],
      ])
      sign.value = b.currentSign ?? 'record'
      const referenceLabel = el('small', '')
      const showBasis = () => {
        referenceLabel.textContent =
          b.basis === 'original'
            ? '保留原始电位'
            : b.basis === 'rhe'
              ? '数据已是 RHE'
              : timeLabel(plan?.ref || b.ref || defaults.ref)
      }
      scale.onchange = () => {
        b.basis = scale.value
        if (b.ref == null) delete b.ref
        showBasis()
        reset()
      }
      sign.onchange = () => (b.currentSign = sign.value)
      const start = input(b.fromX, null, '起点'),
        end = input(b.toX, null, '终点'),
        seg = input(b.segment ?? 1, null, '段')
      let key1, key2
      start.oninput = () => (b[key1] = start.value)
      end.oninput = () => (b[key2] = end.value)
      seg.oninput = () => (b.segment = seg.value)
      const limits = node('batchInterval', start, end, seg)
      const units = el('small', '')
      const reset = () => {
        b.mode = analysis.value
        limits.hidden = units.hidden = !['window', 'rp', 'wave'].includes(b.mode)
        const rp = b.mode === 'rp',
          wave = b.mode === 'wave'
        key1 = rp ? 'graphCenter' : wave ? 'graphLow' : 'fromX'
        key2 = rp ? 'graphWidth' : wave ? 'graphHigh' : 'toX'
        start.value = b[key1] ?? ''
        end.value = b[key2] ?? ''
        start.placeholder = rp ? '过零' : wave ? '下限' : '起点'
        end.placeholder = rp ? '30' : wave ? '上限' : '终点'
        const isE = files[b.id]?.[1] === 'E'
        const potentialUnit = b.basis === 'original' ? 'V（原始参比）' : 'V vs RHE'
        seg.hidden = !isE
        units.textContent = rp
          ? '中心 ' + potentialUnit + ' · 总宽 mV · 段号'
          : wave
            ? '波位 ' + potentialUnit + ' · 段号'
            : isE
              ? potentialUnit + ' · 段号'
              : '时间 / s'
      }
      analysis.onchange = reset
      const refresh = () => {
        const f = files[b.id],
          modes = b.id == null ? ['raw'] : hints.modes[b.id]
        analysis.replaceChildren(...modes.map((m) => new Option(modeTitle(m), m)))
        analysis.value = modes.includes(b.mode) ? b.mode : 'raw'
        scale.hidden = !['V', 'E', 'ZE'].includes(f?.[1])
        scale.querySelector('[value="original"]').hidden = !['V', 'E', 'ZE'].includes(f?.[1])
        if (b.basis == null || (b.basis === 'original' && !['V', 'E', 'ZE'].includes(f?.[1])))
          b.basis = ['unscaled', 'we1'].includes(f?.[5]) ? 'original' : 'raw'
        scale.value = b.basis
        showBasis()
        sign.hidden = f?.[1] !== 'E'
        how.textContent =
          b.id == null
            ? b.source
              ? '未找到原数据 · ' + b.source
              : '未配对'
            : [b.reason, f[4] || types[f[1]], types[f[1]]]
                .filter(Boolean)
                .filter((v, j, a) => a.indexOf(v) === j)
                .join(' · ')
        how.classList.toggle('mismatch', b.id == null)
        reset()
      }
      source.onchange = () => {
        b.id = source.value === '' ? null : +source.value
        if (['unscaled', 'we1'].includes(files[b.id]?.[5]) || b.basis === 'original') delete b.basis
        b.reason = '手选'
        source.title = b.id == null ? '' : nameOf(b.id)
        refresh()
      }
      refresh()
      const first = node(
        'batchSample',
        el('strong', String(i + 1).padStart(2, '0') + (plan ? '　' + code(plan.tech) : '')),
        sample,
        referenceLabel,
      )
      const third = node('', analysis, limits, units)
      if (b.recipe?.length) {
        const keep = el('input', '')
        keep.type = 'checkbox'
        keep.checked = true
        const stored = b.recipe
        keep.onchange = () => (b.recipe = keep.checked ? stored : [])
        third.append(field('保留处理步骤', keep))
      }
      grid.append(node('batchRow', first, node('', source, how), third, node('', scale, sign)))
    })
    const bottom = node('batchFoot')
    if (defaults.recipe?.length) {
      const apply = el('input', '')
      apply.type = 'checkbox'
      apply.checked = !!state.recipe
      apply.onchange = () => (state.recipe = apply.checked)
      bottom.append(field('统一应用当前 ' + defaults.recipe.length + ' 步处理', apply))
    }
    bottom.append(
      btn('序列历史', history),
      el('span', '共 ' + bindings.length + ' 项'),
      action(
        '核对条件',
        async () => {
          const payload = {
            rows,
            title: state.title,
            defaults,
            parent: state.parent,
            bindings: bindings.map((b) => ({ ...b, useRecipe: !!state.recipe })),
          }
          const report = await api('batchReview', payload)
          confirmGroup(report, state)
        },
        'batchCheck',
      ),
    )
    show(rows.length ? '按实验方案配对' : '批量处理所选数据', tools, grid, bottom)
  }
  function confirmGroup(group, state) {
    const rows = node('batchGrid'),
      warnings = group.steps.filter((s) => s.state !== 'complete' && s.warnings.length).length
    for (const [i, s] of group.steps.entries()) {
      const row = node(
        'batchCheckRow',
        el('strong', String(i + 1).padStart(2, '0') + '　' + s.sample),
        el('span', s.source),
        el('span', methodDescription(s)),
        el(
          'span',
          s.state === 'complete'
            ? '保留已有记录'
            : s.shift !== ''
              ? 'RHE 偏移 ' + signed(+s.shift) + ' V'
              : s.basis === 'original'
                ? '原始电位'
                : timeLabel(s.ref),
        ),
      )
      if (s.warnings.length && s.state !== 'complete') row.append(el('p', s.warnings.join('　·　')))
      rows.append(row)
    }
    const duration = select([
      ['10', '每项 10 秒'],
      ['30', '每项 30 秒'],
      ['60', '每项 60 秒'],
      ['3', '每项 3 秒'],
    ])
    duration.value = state.seconds
    duration.id = 'batchTime'
    duration.onchange = () => (state.seconds = duration.value)
    const ack = el('input', '')
    ack.type = 'checkbox'
    ack.id = 'batchAck'
    const note = field('已复核以上差异，保留文件原始点和扫速，按选定条件分析', ack)
    note.hidden = !warnings
    let busy = false
    const commit = async (seconds) => {
      if (warnings && !ack.checked) throw Error('请先核查差异，或返回修改配对')
      if (active || busy) return
      busy = true
      try {
        await stop()
        await api('batchConfirm', { key: group.key, ack: ack.checked })
        active = { key: group.key, seconds, group, cancel: false }
        await proceed()
      } finally {
        busy = false
      }
    }
    const foot = node(
      'batchFoot',
      btn('返回修改', () => editBindings(state)),
      duration,
      btn('直接处理并归档', () => commit(0)),
      action('逐项回放并归档', () => commit(+duration.value), 'batchRun'),
    )
    show(
      '核对实验条件',
      info(
        group.title + ' · ' + group.steps.length + ' 项',
        warnings ? warnings + ' 项需要复核' : '每项将独立保存。数据来自已打开的文件。',
      ),
      rows,
      note,
      foot,
    )
  }
  function instantUI(job) {
    const progress = el('progress', '')
    progress.max = job.group.steps.length
    progress.value = 0
    const msg = el('p', '准备文件…')
    const cancel = btn('完成本项后停止', () => {
      job.cancel = true
      cancel.disabled = true
      msg.textContent = '正在保存当前实验…'
    })
    show(
      '正在处理序列',
      info(job.group.title, '已完成的项目可在历史中单独查看'),
      progress,
      msg,
      node('batchFoot', cancel),
    )
    const prevent = (e) => {
      e.preventDefault()
      cancel.click()
    }
    $('box').addEventListener('cancel', prevent)
    $('box').querySelector('.close').disabled = true
    return {
      render(done) {
        progress.value = done
        msg.textContent = '已完成 ' + done + ' / ' + progress.max + ' 项'
      },
      detach() {
        $('box').removeEventListener('cancel', prevent)
        $('box').querySelector('.close').disabled = false
      },
    }
  }
  async function proceed() {
    const job = active
    if (!job) return
    const { key, seconds, group } = job
    let tracker = null
    try {
      if (!seconds) {
        tracker = instantUI(job)
        for (let i = 0; i < group.steps.length; i++) {
          const state = await api('batchNext', { key, seconds })
          tracker.render(state.done)
          if (state.state !== 'running') break
          if (job.cancel) {
            await api('batchStop', { key })
            break
          }
          await new Promise((r) => setTimeout(r, 0))
        }
        active = null
        return await details(key)
      }
      const item = await api('batchNext', { key, seconds })
      if ($('box').open) $('box').close()
      presentRecord(files, [item.id], item.settings)
      const label = who(item.index, group.steps.length) + '　' + item.settings.sample
      text('batchNow', label)
      $('batchNow').hidden = false
      startPlayback(item.record)
      status('序列回放 · ' + label)
    } catch (e) {
      if (playing) freeze(false)
      await api('batchStop', { key }).catch(() => {})
      active = null
      $('batchNow').hidden = true
      await details(key).catch(() => {})
      throw e
    } finally {
      tracker?.detach()
    }
  }
  async function finish(stop = false) {
    if (!active) return
    const { key } = active
    ++serial
    clearTimeout(timer)
    let result
    try {
      result = await api(stop ? 'batchStop' : 'batchFinish', { key })
    } catch (e) {
      await api('batchStop', { key }).catch(() => {})
      active = null
      throw e
    } finally {
      freeze(false)
      $('batchNow').hidden = true
    }
    if (result.state === 'running') return proceed()
    active = null
    if (stop) {
      const group = await api('batchDetails', { key })
      const last = group.steps.filter((s) => s.file && ['complete', 'stopped'].includes(s.state)).at(-1)
      if (last) await restoreRecord(last.file)
    } else schedule(0)
    text('live', result.state === 'complete' ? '序列已归档' : '序列已停止 · 已保存记录保留')
    await details(key)
    if (result.error) issue(Error(result.error))
  }
  async function details(key) {
    const group = await api('batchDetails', { key })
    const rows = node('batchGrid')
    const count = group.steps.filter((s) => s.state === 'complete').length
    const canContinue = group.steps.some((s) => s.state !== 'complete')
    for (const [i, s] of group.steps.entries()) {
      const row = node(
        'batchResult',
        el('strong', String(i + 1).padStart(2, '0') + '　' + s.sample),
        el('span', s.source),
        el('span', methodDescription(s)),
        el('span', stateName(s.state)),
      )
      if (s.file && ['complete', 'stopped', 'incomplete'].includes(s.state))
        row.append(btn('打开分析', () => restoreRecord(s.file)))
      if (group.trial && s.waitBefore) {
        const confirmed = s.waitConfirmed?.time
        row.append(el('p', '运行前人工等待：' + s.waitBefore +
          (confirmed ? ' · 确认记录 ' + confirmed.replace('T', ' ') : '')))
      }
      if (s.error) row.append(el('p', s.error))
      if (s.check?.text) row.append(el('p', s.check.text))
      if (s.note || s.warnings?.length) {
        const d = el('details', '')
        d.append(el('summary', s.warnings.length ? '结果和条件差异' : '分析结果'))
        if (s.note) d.append(el('p', s.note))
        for (const msg of s.warnings) d.append(el('p', msg))
        row.append(d)
      }
      rows.append(row)
    }
    const foot = node('batchFoot', btn('全部序列', history))
    if (canContinue && group.trial) {
      const resume = btn('继续试读未完成项', () => trialQueue.open(group))
      resume.id = 'resumeTrial'
      foot.append(resume)
    } else if (canContinue)
      foot.append(
        btn('接着处理未完成项', async () => {
          const rem = await api('batchResume', { key })
          rem.key = key
          await open(!!rem.rows.length, rem)
        }),
      )
    if (count) {
      const save = async (cmd) => {
        foot.inert = true
        text('feedback', '正在整理已完成的实验…')
        try {
          text('feedback', await api(cmd, { key }))
        } finally {
          foot.inert = false
        }
      }
      foot.append(
        btn('多页 PDF', () => save('batchPdf')),
        action('汇总 Excel', () => save('batchExcel'), 'batchXlsx'),
      )
    }
    show(
      group.trial ? '连续试读记录 · 模拟信号' : '序列记录',
      info(
        group.title,
        '已完成 ' +
          count +
          ' / ' +
          group.steps.length +
          ' 项　' +
          group.created.replace('T', ' ') +
          '　' +
          stateName(group.state),
      ),
      rows,
      foot,
    )
  }
  async function history() {
    const list = await api('batchHistory')
    const body = node('batchGrid')
    for (const group of list) {
      const b = btn('', () => details(group.key))
      b.className = 'record'
      b.disabled = group.state === 'unavailable'
      b.append(
        el('strong', (group.trial ? '试读　' : '') + group.title),
        el(
          'small',
          group.created.replace('T', ' ') +
            '　' +
            stateName(group.state) +
            ' · ' +
            group.done +
            ' / ' +
            group.count +
            ' 项',
        ),
      )
      body.append(b)
    }
    if (!list.length) body.append(el('p', '连续试读、配对回放和批量分析的记录与汇总都会保存在这里。'))
    show(
      '序列历史',
      body,
      node(
        'batchFoot',
        btn('单项记录', historyList),
        btn('配对实验方案', () => open(true)),
      ),
    )
  }
  return {
    attach,
    history,
    details,
    finish,
    open,
    get active() {
      return !!active
    },
  }
})()
