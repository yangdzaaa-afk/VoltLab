'use strict'
const worklistLabel = (zh, en) => typeof planLabel === 'function' ? planLabel(zh, en) : zh
const batches = (() => {
  let active = null
  const stateName = (k) =>
    ({
      complete: worklistLabel('完成', 'Complete'),
      stopped: worklistLabel('中止', 'Stopped'),
      incomplete: worklistLabel('部分记录', 'Partial record'),
      missing: worklistLabel('缺少文件', 'Missing file'),
      pending: worklistLabel('待处理', 'Pending'),
      error: worklistLabel('异常', 'Error'),
      recording: worklistLabel('记录中', 'Recording'),
      running: worklistLabel('运行中', 'Running'),
      waiting: worklistLabel('等待确认', 'Waiting'),
      cancelled: worklistLabel('已取消', 'Cancelled'),
      unavailable: worklistLabel('无法读取', 'Unavailable'),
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
    r?.kind === 'total' ? worklistLabel('实测偏移 ', 'Measured offset ') + r.offset + ' V' : r ? 'pH ' + r.ph + ' · ' + r.temp + ' °C' : ''
  const modeTitle = (m) =>
    ({
      rp: worklistLabel('极化电阻', 'Polarization resistance'),
      wave: worklistLabel('半对数图', 'Semilog plot'),
      negative: worklistLabel('Bode 负相位', 'Bode negative phase'),
      window: worklistLabel('区间统计', 'Interval statistics'),
      raw: worklistLabel('曲线与极值', 'Curve and extrema'),
    })[m] || modeName(m)
  function methodDescription(s) {
    const g = s.graph
    if (s.channels) return trialQueue.modeLabel(s, s.mode)
    if (s.kind === 'Z' && s.mode === 'raw') return 'Nyquist'
    if (s.mode !== 'special' || !g) return modeTitle(s.mode)
    const summary = modeTitle(g.graphKind) + worklistLabel(' · 第 ' + g.graphSegment + ' 段', ' · Segment ' + g.graphSegment)
    if (g.graphKind === 'rp')
      return (
        summary +
        ' · ' +
        (g.graphCenter !== '' ? g.graphCenter + ' V vs RHE' : worklistLabel('自动过零', 'Automatic zero crossing')) +
        ' · ' +
        g.graphWidth +
        ' mV' +
        (s.area ? ' · ' + s.area + ' cm²' : '')
      )
    return (
      summary +
      (g.graphLow !== '' ? ' · ' + g.graphLow + ' ～ ' + g.graphHigh + ' V vs RHE' : worklistLabel(' · 全段搜索', ' · Entire segment'))
    )
  }
  const nameOf = (i) =>
    files[i]
      ? [files[i][0], files[i][3] ? files[i][3] + ' mV/s' : null, files[i][2].toLocaleString() + worklistLabel(' 点', ' points')]
          .filter(Boolean)
          .join('　')
      : ''
  function attach() {
    bind('matchQueue', () => open(true))
    bind('trialQueue', () => trialQueue.open())
    bind('deviceQueue', () => deviceQueue.open())
    bind('frameQueue', () => trialQueue.open(null, true))
    bind('batchFiles', () => open(false))
    bind('batchHistory', history)
  }
  async function open(planned = false, resume = null) {
    if (active || playing) return
    const rows = resume?.rows ?? (planned ? queue : [])
    if (!planned && rows.length)
      throw Error(worklistLabel('请从已导入曲线重新选择批量分析。', 'Start a batch analysis from the imported curves.'))
    if (!files.length || (!rows.length && !resume && planned)) {
      const msg = rows.length
        ? worklistLabel('已编排 ' + rows.length + ' 项实验。导入已保存的实验文件来核对条件、逐项回放并自动归档。', rows.length + ' experiments scheduled. Import saved experiment files to review conditions, replay each item and archive automatically.')
        : worklistLabel('先导入已有文件，或在左侧设置好实验后加入序列。', 'Import existing files or set experiment parameters on the left and add them to a sequence.')
      const nodes = [
        planned
          ? info(worklistLabel('离线回放', 'Offline playback'), msg)
          : info(worklistLabel('批量分析', 'Batch analysis'), worklistLabel(
              '导入实验数据后，勾选要一起分析的曲线。',
              'Import data and select the curves to analyze together.',
            )),
      ]
      if (rows.length || !files.length)
        nodes.push(
          action(
            worklistLabel('导入数据', 'Import data'),
            async () => {
              await importFiles()
              if (files.length)
                await open(planned, resume?.key ? await api('batchResume', { key: resume.key }) : resume)
            },
            'batchImport',
          ),
        )
      if (files.length) nodes.push(action(worklistLabel('直接分析所选数据', 'Analyze selected data directly'), () => open(false), 'batchOnly'))
      nodes.push(btn(worklistLabel('已归档的序列', 'Archived sequences'), history))
      dialog(planned ? worklistLabel('实验序列', 'Experiment sequence') : worklistLabel('批量分析所选数据', 'Batch analysis'), nodes)
      return
    }
    const ids = checked()
    if (!rows.length && !resume && !ids.length) throw Error(worklistLabel('请在左侧先勾选曲线', 'Select curves on the left first.'))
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
    const title = input(state.title, 'batchTitle', worklistLabel('组名', 'Group name'))
    title.oninput = () => (state.title = title.value)
    const mode = select([
      ['raw', worklistLabel('曲线与极值', 'Curve and extrema')],
      ['autopeak', worklistLabel('自动寻峰', 'Automatic peak finding')],
      ['eis', worklistLabel('快速 RC 拟合', 'Quick RC fitting')],
      ['bode', worklistLabel('Bode 幅值', 'Bode magnitude')],
      ['chargeTime', worklistLabel('累积电量', 'Accumulated charge')],
      ['currentRatio', worklistLabel('电流比', 'Current ratio')],
      ['corrosion', worklistLabel('腐蚀分析', 'Corrosion analysis')],
      ['rp', worklistLabel('极化电阻', 'Polarization resistance')],
      ['wave', worklistLabel('半对数图', 'Semilog plot')],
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
      field(worklistLabel('记录组名', 'Record group name'), title),
      field(worklistLabel('统一分析', 'Common analysis'), mode),
      btn(worklistLabel('应用到兼容项', 'Apply to compatible items'), setAll),
    )
    if (rows.length) {
      tools.append(
        btn(worklistLabel('按导入顺序配对', 'Match by import order'), async () => {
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
        ...[worklistLabel('步骤与样品', 'Steps and samples'), worklistLabel('来源与通道', 'Sources and channels'), worklistLabel('分析方法', 'Analysis method'), worklistLabel('导入标度与电流', 'Import scale and current')].map((t) => el('b', t)),
      ),
    )
    bindings.forEach((b, i) => {
      const plan = rows[i]
      const ids = hints.choices[i]?.ids ?? files.map((_, k) => k)
      const sample = input(b.sample, null, worklistLabel('样品名称', 'Sample name'))
      sample.setAttribute('aria-label', worklistLabel('第 ' + (i + 1) + ' 项样品', 'Sample ' + (i + 1)))
      sample.oninput = () => (b.sample = sample.value)
      const source = select([['', worklistLabel('请选择数据', 'Select data')], ...ids.map((k) => [k, nameOf(k)])])
      source.className = 'batchSource'
      source.value = b.id ?? ''
      source.title = b.id == null ? '' : nameOf(b.id)
      const analysis = select([])
      analysis.className = 'batchMode'
      const how = el('small', '')
      const scale = select([
        ['raw', worklistLabel('参比 → RHE', 'Reference → RHE')],
        ['rhe', worklistLabel('已是 RHE', 'Already RHE')],
        ['original', worklistLabel('原始电位', 'Raw potential')],
      ])
      scale.value = b.basis ?? 'raw'
      const sign = select([
        ['record', worklistLabel('按记录', 'As recorded')],
        ['cathodic', worklistLabel('还原为正', 'Reduction positive')],
        ['anodic', worklistLabel('氧化为正', 'Oxidation positive')],
      ])
      sign.value = b.currentSign ?? 'record'
      const referenceLabel = el('small', '')
      const showBasis = () => {
        referenceLabel.textContent =
          b.basis === 'original'
            ? worklistLabel('保留原始电位', 'Keep raw potential')
            : b.basis === 'rhe'
              ? worklistLabel('数据已是 RHE', 'Data already in RHE')
              : timeLabel(plan?.ref || b.ref || defaults.ref)
      }
      scale.onchange = () => {
        b.basis = scale.value
        if (b.ref == null) delete b.ref
        showBasis()
        reset()
      }
      sign.onchange = () => (b.currentSign = sign.value)
      const start = input(b.fromX, null, worklistLabel('起点', 'Start')),
        end = input(b.toX, null, worklistLabel('终点', 'End')),
        seg = input(b.segment ?? 1, null, worklistLabel('段', 'Segment'))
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
        start.placeholder = rp ? worklistLabel('过零', 'Zero crossing') : wave ? worklistLabel('下限', 'Lower limit') : worklistLabel('起点', 'Start')
        end.placeholder = rp ? '30' : wave ? worklistLabel('上限', 'Upper limit') : worklistLabel('终点', 'End')
        const isE = files[b.id]?.[1] === 'E'
        const potentialUnit = b.basis === 'original' ? worklistLabel('V（原始参比）', 'V (raw reference)') : 'V vs RHE'
        seg.hidden = !isE
        units.textContent = rp
          ? worklistLabel('中心 ', 'Center ') + potentialUnit + worklistLabel(' · 总宽 mV · 段号', ' · Total width mV · Segment')
          : wave
            ? worklistLabel('波位 ', 'Wave position ') + potentialUnit + worklistLabel(' · 段号', ' · Segment')
            : isE
              ? potentialUnit + worklistLabel(' · 段号', ' · Segment')
              : worklistLabel('时间 / s', 'Time / s')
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
              ? worklistLabel('未找到原数据 · ', 'Original data not found · ') + b.source
              : worklistLabel('未配对', 'Unmatched')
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
        third.append(field(worklistLabel('保留处理步骤', 'Keep processing steps'), keep))
      }
      grid.append(node('batchRow', first, node('', source, how), third, node('', scale, sign)))
    })
    const bottom = node('batchFoot')
    if (defaults.recipe?.length) {
      const apply = el('input', '')
      apply.type = 'checkbox'
      apply.checked = !!state.recipe
      apply.onchange = () => (state.recipe = apply.checked)
      bottom.append(field(worklistLabel('统一应用当前 ' + defaults.recipe.length + ' 步处理', 'Apply current ' + defaults.recipe.length + ' processing steps to all'), apply))
    }
    bottom.append(
      btn(worklistLabel('序列历史', 'Sequence history'), history),
      el('span', worklistLabel('共 ' + bindings.length + ' 项', bindings.length + ' items')),
      action(
        worklistLabel('核对条件', 'Review conditions'),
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
    show(rows.length ? worklistLabel('按实验方案配对', 'Match experiment plans') : worklistLabel('批量处理所选数据', 'Batch-process selected data'), tools, grid, bottom)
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
            ? worklistLabel('保留已有记录', 'Retain existing record')
            : s.shift !== ''
              ? worklistLabel('RHE 偏移 ', 'RHE offset ') + signed(+s.shift) + ' V'
              : s.basis === 'original'
                ? worklistLabel('原始电位', 'Raw potential')
                : timeLabel(s.ref),
        ),
      )
      if (s.warnings.length && s.state !== 'complete') row.append(el('p', s.warnings.join('　·　')))
      rows.append(row)
    }
    const duration = select([
      ['10', worklistLabel('每项 10 秒', '10 s / item')],
      ['30', worklistLabel('每项 30 秒', '30 s / item')],
      ['60', worklistLabel('每项 60 秒', '60 s / item')],
      ['3', worklistLabel('每项 3 秒', '3 s / item')],
    ])
    duration.value = state.seconds
    duration.id = 'batchTime'
    duration.onchange = () => (state.seconds = duration.value)
    const ack = el('input', '')
    ack.type = 'checkbox'
    ack.id = 'batchAck'
    const note = field(worklistLabel('已复核以上差异，保留文件原始点和扫速，按选定条件分析', 'I reviewed the differences. Retain original data points and scan rates; analyze using the selected conditions.'), ack)
    note.hidden = !warnings
    let busy = false
    const commit = async (seconds) => {
      if (warnings && !ack.checked) throw Error(worklistLabel('请先核查差异，或返回修改条件', 'Review the differences first, or return to edit the conditions.'))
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
      btn(worklistLabel('返回修改', 'Back to edit'), () => editBindings(state)),
      action(worklistLabel('直接处理并归档', 'Process and archive directly'), () => commit(0), 'batchProcess'),
    )
    if (state.rows.length)
      foot.append(
        duration,
        action(worklistLabel('逐项回放并归档', 'Replay and archive sequentially'), () => commit(+duration.value), 'batchRun'),
      )
    show(
      worklistLabel('核对实验条件', 'Review experiment conditions'),
      info(
        group.title + worklistLabel(' · ' + group.steps.length + ' 项', ' · ' + group.steps.length + ' items'),
        warnings ? worklistLabel(warnings + ' 项需要复核', warnings + ' items require review') : worklistLabel('每项将独立保存。数据来自已打开的文件。', 'Each item will be saved independently. Data come from the open files.'),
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
    const msg = el('p', worklistLabel('准备文件…', 'Preparing files…'))
    const cancel = btn(worklistLabel('完成本项后停止', 'Stop after this item'), () => {
      job.cancel = true
      cancel.disabled = true
      msg.textContent = worklistLabel('正在保存当前实验…', 'Saving current experiment…')
    })
    show(
      worklistLabel('正在处理序列', 'Processing sequence'),
      info(job.group.title, worklistLabel('已完成的项目可在历史中单独查看', 'Completed items can be viewed individually in History.')),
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
        msg.textContent = worklistLabel('已完成 ' + done + ' / ' + progress.max + ' 项', 'Completed ' + done + ' / ' + progress.max + ' items')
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
      status(worklistLabel('序列回放 · ', 'Sequence playback · ') + label)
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
    text('live', result.state === 'complete' ? worklistLabel('序列已归档', 'Sequence archived') : worklistLabel('序列已停止 · 已保存记录保留', 'Sequence stopped · Saved records retained'))
    await details(key)
    if (result.error) issue(Error(result.error))
  }
  const sourceLabel = (group) => ({
    sample: worklistLabel('样品测量', 'Sample measurement'),
    bench: worklistLabel('台架记录', 'Bench record'),
    trial: worklistLabel('模拟信号', 'Simulated signal'),
    paired: worklistLabel('文件配对', 'Matched files'),
    analysis: worklistLabel('批量分析', 'Batch analysis'),
  })[group.source] || (group.trial ? worklistLabel('模拟信号', 'Simulated signal') : worklistLabel('来源未核实', 'Source unverified'))
  function reviewText(step) {
    if (!step.receipt) return
    const result = {
      verified: worklistLabel('记录已核对', 'Record verified'),
      missing: worklistLabel('缺少请求报文', 'Missing request data'),
      mismatch: worklistLabel('序列和文件状态冲突', 'Sequence and file states conflict'),
      invalid: worklistLabel('记录未通过核对', 'Record not verified'),
      incomplete: worklistLabel('记录无结束状态', 'No final record state'),
    }[step.receipt]
    const parts = [result]
    if (step.indexState) parts.push(worklistLabel('序列索引 ', 'Sequence index ') + stateName(step.indexState))
    if (step.recordState) parts.push('VLT ' + stateName(step.recordState))
    if (step.reviewIssue) parts.push(step.reviewIssue)
    return parts.filter(Boolean).join(' · ')
  }
  async function openStep(group, step, index) {
    if (playing) return historyList()
    if (group.source !== 'sample') return restoreRecord(step.file)
    // Recheck the selected VLT against its sequence at read time, even if it was replaced after browsing.
    await restoreRecord({ file: step.file, sequenceKey: group.key, sequenceIndex: index })
    if (step.receipt === 'verified' && step.recordState === 'complete') return
    const message = worklistLabel('只读分析 · ', 'Read-only analysis · ') + reviewText(step)
    const single = $('box').open && $('box').querySelector('.benchSingle')
    if (single) single.append(el('p', message))
    else text('live', message)
  }
  async function details(key, fromHistory = false) {
    const group = await api('batchDetails', { key })
    const rows = node('batchGrid')
    const count = group.steps.filter((s) => s.state === 'complete').length
    const canContinue = !group.recoveryBlocked && count < group.steps.length
    for (const [i, s] of group.steps.entries()) {
      const row = node(
        'batchResult',
        el('strong', String(i + 1).padStart(2, '0') + '　' + s.sample),
        el('span', s.source),
        el('span', methodDescription(s)),
        el('span', stateName(s.state)),
      )
      const canOpen = group.source === 'sample'
        ? s.canOpen === true && !!s.receipt
        : !s.receipt && s.canOpen !== false && ['complete', 'stopped', 'incomplete'].includes(s.state)
      if (s.file && canOpen)
        row.append(btn(s.receipt && s.receipt !== 'verified'
          ? worklistLabel('只读分析', 'Read only')
          : worklistLabel('打开分析', 'Open analysis'), () => openStep(group, s, i)))
      if (s.receipt) row.append(el('p', reviewText(s)))
      if (group.trial && s.waitBefore) {
        const confirmed = s.waitConfirmed?.time
        row.append(el('p', worklistLabel('运行前人工等待：', 'Manual wait before run: ') + s.waitBefore +
          (confirmed ? worklistLabel(' · 确认记录 ', ' · Confirmed ') + confirmed.replace('T', ' ') : '')))
      }
      if (s.variableEndpoint) row.append(el('p', (s.type === 'PSA' ? worklistLabel('PSA 按仪器标记结束 · 溶出保护 ', 'PSA device endpoint · stripping guard ') : worklistLabel('BE 实测截止 · 保护上限 ', 'BE measured endpoint · guard ')) + s.guardPoints + worklistLabel(' 点', ' points') + (Number.isFinite(s.guardSeconds) ? ' / ' + Number(s.guardSeconds.toPrecision(8)) + ' s' : '') + (s.recordedPoints != null ? (s.type === 'PSA' ? worklistLabel(' · 共收 ', ' · Total readings ') : worklistLabel(' · 实收 ', ' · Recorded ')) + s.recordedPoints + worklistLabel(' 点', ' points') : '')))
      if (s.chargeEndpoint) row.append(el('p', worklistLabel('i–t 电量/时长截止 · ', 'i-t charge/time endpoint · ') + '|Q| ≥ ' + s.chargeLimitC + ' C / ' + s.maximumDurationS + ' s · ' + s.maximumSamples + worklistLabel(' 点上限', ' samples max') + (s.recordedPoints != null ? worklistLabel(' · 实收 ', ' · Recorded ') + s.recordedPoints + worklistLabel(' 点', ' samples') : '')))
      if (s.timedWindow) row.append(el('p', worklistLabel('IMPT 原厂定时 · 保护上限 ', 'IMPT native timed endpoint · guard ') + s.guardWindows + worklistLabel(' 窗 / ', ' windows / ') + s.guardSeconds + ' s' + (s.recordedPoints != null ? worklistLabel(' · 实际存点 ', ' · Stored points ') + s.recordedPoints : '')))
      if (s.error) row.append(el('p', s.error))
      if (s.check?.text) row.append(el('p', s.check.text))
      if (s.note || s.warnings?.length) {
        const d = el('details', '')
        d.append(el('summary', s.warnings?.length ? worklistLabel('结果和条件差异', 'Results and condition differences') : worklistLabel('分析结果', 'Analysis results')))
        if (s.note) d.append(el('p', s.note))
        for (const msg of s.warnings || []) d.append(el('p', msg))
        row.append(d)
      }
      rows.append(row)
    }
    const foot = node('batchFoot', btn(worklistLabel('全部序列', 'All sequences'), history))
    // Historical bench and synthetic data remain available for analysis only.
    // Sample continuation always goes back through the device review dialog.
    if (group.recoveryBlocked)
      rows.append(el('p', worklistLabel(
        '保留原记录。如需再测，请按原方案新建序列并重新核对。',
        'Original records retained. For a new run, create and review a new sequence based on the original plan.',
      )))
    else if (canContinue && group.deviceQueue && group.source === 'sample') {
      if (document.body.classList.contains('historyAnalysis'))
        rows.append(el('p', worklistLabel('如需续测，请在测量窗口的序列记录中重新核对。', 'To continue, review the sequence in the measurement window.')))
      else if (!playing && !watching && !deviceQueue.active)
        foot.append(btn(worklistLabel('核对并续做未完成测量', 'Review and resume unfinished measurements'), () => deviceQueue.open(group)))
    } else if (canContinue && group.trial && !fromHistory) {
      const resume = btn(worklistLabel('继续试读未完成项', 'Resume unfinished trials'), () => trialQueue.open(group))
      resume.id = 'resumeTrial'
      foot.append(resume)
    } else if (canContinue && !group.deviceQueue && !group.trial &&
        (group.source === 'analysis' || (!fromHistory && group.source === 'paired')))
      foot.append(
        btn(worklistLabel('接着处理未完成项', 'Continue unfinished items'), async () => {
          const rem = await api('batchResume', { key })
          rem.key = key
          await open(!fromHistory && group.source === 'paired', rem)
        }),
      )
    if (count) {
      const save = async (cmd) => {
        foot.inert = true
        text('feedback', worklistLabel('正在整理已完成的实验…', 'Preparing completed experiments…'))
        try {
          text('feedback', await api(cmd, { key }))
        } finally {
          foot.inert = false
        }
      }
      foot.append(
        btn(worklistLabel('多页 PDF', 'Multipage PDF'), () => save('batchPdf')),
        action(worklistLabel('汇总 Excel', 'Excel summary'), () => save('batchExcel'), 'batchXlsx'),
      )
    }
    show(
      worklistLabel('序列记录 · ', 'Sequence record · ') + sourceLabel(group),
      info(
        group.title,
        worklistLabel('已完成 ', 'Completed ') +
          count +
          ' / ' +
          group.steps.length +
          worklistLabel(' 项　', ' items · ') +
          group.created.replace('T', ' ') +
          '　' +
          stateName(group.state) + (group.indexState && group.indexState !== group.state
            ? worklistLabel(' · 原索引 ', ' · Original index ') + stateName(group.indexState) : ''),
      ),
      rows,
      foot,
    )
  }
  async function history() {
    if (playing) return historyList()
    const list = await api('batchHistory')
    const body = node('batchGrid')
    for (const group of list) {
      const b = btn('', () => details(group.key, true))
      b.className = 'record'
      b.disabled = group.state === 'unavailable'
      b.append(
        el('strong', sourceLabel(group) + ' · ' + group.title),
        el(
          'small',
          group.created.replace('T', ' ') +
            '　' +
            stateName(group.state) +
            ' · ' +
            group.done +
            ' / ' +
            group.count +
            worklistLabel(' 项', ' items'),
        ),
      )
      body.append(b)
    }
    if (!list.length) body.append(el('p', worklistLabel('样品测量序列和批量分析记录会保存在这里。', 'Sample measurement sequences and batch analyses are saved here.')))
    show(
      worklistLabel('序列历史', 'Sequence history'),
      body,
      node(
        'batchFoot',
        btn(worklistLabel('单项记录', 'Individual records'), historyList),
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
