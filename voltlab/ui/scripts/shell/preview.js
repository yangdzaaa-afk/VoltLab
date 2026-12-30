'use strict'

const styles = {}
function switchView(v) {
  const changed = view !== v
  conditionScope.switch(v)
  if (changed) {
    plotNav.tool('')
    styles[view] = paper()
    $('styleForm').reset()
    formSet($('styleForm'), styles[v] || {})
    panel(false)
    document.body.classList.remove('focus')
    text('focus', '展开')
  }
  view = v
  document.body.classList.toggle('planView', v === 'wave')
  for (const id of ['wave', 'curve']) $(id).classList.toggle('selected', v === id)
  text('analysisTab', v === 'wave' ? uiLanguage.label('实验条件', 'Conditions') : uiLanguage.label('分析', 'Analysis'))
  $('resultTab').hidden = v !== 'curve'
  desk.decorate($('focus'))
  $('windowBar').hidden = v !== 'curve' || $('mode').value !== 'window'
  if (v === 'curve') {
    $('detail').hidden = true
    updateSelection()
  } else {
    showResistor(false)
    $('next').hidden = false
    $('resultTitle').hidden = false
    $('measureNote').hidden = true
    text('plotName', methods[tech][0] + ' · 设定波形')
  }
  schedule(0)
}
function payload() {
  const ids = checked(),
    k = files[ids[0]]?.[1]
  const o = {
    ...Object.fromEntries(new FormData($('options'))),
    area: conditionScope.area(),
    limit: $('limit').value,
    ref: ref(),
    paper: paper(),
  }
  if (view === 'curve' && !playing && ids.length && !internalSelection(ids) && !we1Selection(ids))
    o.conditionMode = conditionScope.mode()
  if (['original', 'recorded'].includes(o.basis)) {
    delete o.ref
    o.shift = ''
  }
  if (we1Selection(ids)) {
    o.basis = 'original'
    delete o.ref
    o.shift = ''
  }
  if (internalSelection(ids) || we1Selection(ids)) {
    o.area = ''
    o.r = ''
    o.currentSign = 'record'
    if (!we1Selection(ids)) delete o.basis
    delete o.ref
  }
  if (k !== 'E') {
    o.r = ''
    o.cycle = ''
    o.scan = ''
  }
  if (
    ids.length !== 1 ||
    !['STEP', 'CA', 'CC', 'SSF'].includes(files[ids[0]]?.[4]) ||
    !['raw', 'chargeTime', 'ssfSweep', 'ssfHold'].includes(o.mode)
  )
    delete o.stageTail
  if (o.mode !== 'netCharge') delete o.beResidual
  if (o.mode !== 'fourier') delete o.ftView
  if (!o.ftView || +o.limit < 100 || o.ftAlignment !== 'aligned') delete o.ftAlignment
  if (!o.ftView || !/^(all|h[1-6])$/.test(o.ftView)) delete o.ftMethod
  if (o.mode === 'report') o.quant = quant.get()
  if (o.mode === 'cvmodel') o.cvmodel = cvSim.get()
  if (o.mode === 'circuit') o.circuit = circuits.get()
  if (o.mode !== 'manual') delete o.manualData
  if (['autopeak', 'manual', 'special', 'corrosion', 'cvmodel', 'fourier'].includes(o.mode)) {
    o.cycle = ''
    o.scan = ''
    o.r = ''
  }
  if (o.mode === 'transform') {
    o.cycle = ''
    o.r = ''
  }
  if (o.mode === 'window') {
    o.cycle = ''
    if (k !== 'E') o.relationship = 'curve'
  }
  if (activeSteps().length) o.recipe = activeSteps()
  if (linked && !internalSelection(ids) && !we1Selection(ids)) o.conditionsFrom = linked
  return { ids, o }
}
function schedule(ms = 220, retain = false) {
  projectMenu.check()
  if (view === 'curve') hand.sync()
  plotNav.before()
  chartNotes.sync()
  const missing =
    view === 'curve' &&
    $('options').elements.basis.value === 'original' &&
    checked().some((i) => files[i][5] === 'unscaled')
  $('strip').classList.toggle('nativeVoltage', missing)
  $('nativeStatus').hidden = !missing
  const passive = we1Selection()
  $('strip').classList.toggle('we1Voltage', passive)
  $('we1Status').hidden = !passive
  if (playing) return configureLive(ms)
  clearTimeout(timer)
  const r = ++revision
  for (const id of ['xlsx', 'png', 'svg', 'pdf', 'snapshot', 'vlt', 'preferredExport']) $(id).disabled = true
  if (retain) $('plot').classList.add('pending')
  else {
    $('plot').removeAttribute('src')
    $('empty').hidden = false
  }
  renderChecks([])
  text('empty', '正在更新…')
  text('readout', '')
  text('notes', '')
  text('shift', internalSelection() ? '内置电阻 · 不换算 RHE' : 'RHE …')
  clearMetrics()
  for (const line of $('files').children) line.style.removeProperty('--series')
  text('source', view === 'wave' ? '设定值 · 未采集' : '文件数据')
  $('play').disabled = view === 'wave' || !payload().ids.length
  timer = setTimeout(async () => {
    try {
      const internal = internalSelection(),
        passive = we1Selection()
      // Experiment preview gets its own reference result directly from the
      // validated plan. Incomplete raw conditions are not a conversion error.
      const needsRef =
        !internal &&
        !passive &&
        view !== 'wave' &&
        ['E', 'V', 'ZE'].includes(files[checked()[0]]?.[1]) &&
        $('options').elements.basis.value === 'raw'
      const shift = needsRef ? await api('reference', ref()) : null
      if (r !== revision) return
      const original = view === 'curve' && $('options').elements.basis.value === 'original'
      const individual = view === 'curve' && $('options').elements.basis.value === 'recorded'
      text(
        'shift',
        internal
          ? '内置电阻 · 不换算 RHE'
          : passive
            ? 'WE1 原始读数 · 不换算 RHE'
            : needsRef
              ? 'RHE = E参比 ' + signed(shift) + ' V'
              : missing
                ? '未记录参比 · 显示原始电位'
                : original
                  ? '原始电位 · 不换算 RHE'
                  : individual
                    ? '各记录参比 · 分别换算 RHE'
                    : '当前数据不换算电位',
      )
      if (view === 'wave') {
        const d = await api('wave', { ...row(), paper: paper(), detail: planDetails })
        if (r !== revision) return
        text(
          'shift',
          d.shift == null
            ? '原始参比电位 · RHE 偏移未知'
            : currentBasis === 'rhe'
              ? 'RHE 输入 · 实际 E参比 = RHE ' + signed(-d.shift) + ' V'
              : '原始参比输入 · RHE = E参比 ' + signed(d.shift) + ' V',
        )
        plotNav.shown(d.geometry, [d.unit, d.axis])
        image(d.img)
        text('resultTitle', '电位对照 / V')
        const table = el('table', '')
        table.innerHTML = '<tr><th>设定</th><th>RHE</th><th>参比</th></tr>'
        for (const [key, vs] of Object.entries(d.values)) {
          const tr = table.insertRow()
          for (const s of [
            fieldName(tech, key).split(' /')[0],
            ...vs.map((v) => (v == null ? '—' : (Math.abs(v) < 0.00005 ? 0 : v).toFixed(4))),
          ])
            tr.insertCell().textContent = s
        }
        if (Object.keys(d.values).length) $('notes').append(table)
        else text('notes', '当前方法无固定电位设定')
        planReport(d)
        const duration =
          d.duration != null
            ? (d.stopCondition?.timeLimitS != null ? '≤ ' : '') + time(d.duration)
            : tech === 'cp'
              ? '时长随电位变化'
              : tech === 'psa'
                ? '达到终止电位结束'
                : '时长待定'
        $('readout').append(el('b', code(tech)), el('span', d.note), el('b', duration))
        text('hint', '仅显示实验设定，未向仪器发送指令。')
        status('离线编排　·　' + methods[tech][0] + '　·　' + d.axis)
      } else {
        text('resultTitle', $('mode').value === 'window' ? '区间结果' : '分析结果')
        $('measureNote').classList.remove('pending')
        text('hint', '')
        text('currentRule', '')
        const p = payload()
        if (!p.ids.length) {
          $('viewTools').hidden = true
          text(
            'empty',
            files.length
              ? '点击左侧文件名查看曲线，勾选多条可叠加'
              : '导入 BIN、TXT、CSV 或 TMP 查看曲线\n也可以监测目录，保存后自动加载新 BIN',
          )
          status('等待数据')
          return
        }
        const result = await api('preview', p)
        const [, , names, , labels] = result
        if (r !== revision) return
        display(result)
        text(
          'source',
          (+p.o.limit < 100 ? '回看 ' + p.o.limit + '% · ' : '') +
            (axes.fit ? p.ids.length + ' 组数据' : names.length + ' 条曲线'),
        )

        for (const id of ['xlsx', 'png', 'svg', 'pdf', 'snapshot', 'vlt', 'preferredExport'])
          $(id).disabled = +p.o.limit < 100 || !!axes.warning
        if (axes.warning) {
          status(axes.warning)
          return
        }
        status(labels.join('　/　') + '　　' + names.map((n, i) => i + 1 + ' · ' + n).join('　'))
      }
    } catch (e) {
      if (r === revision) {
        $('plot').removeAttribute('src')
        $('empty').hidden = false
        text('empty', e.message)
        text('measureNote', e.message)
        issue(e)
      }
    }
  }, ms)
}
function image(src) {
  $('plot').classList.remove('pending')
  $('empty').hidden = true
  $('plot').src = 'data:image/svg+xml;base64,' + src
}
