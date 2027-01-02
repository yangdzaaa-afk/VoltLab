'use strict'

// Explicit presentation strings only; isolated controller tests default to Chinese.
const conversionLabel = (zh, en) => typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)

// Conversion stays separate from the traces, reference settings and playback in the current analysis.
async function convertBin() {
  const files = await api('convertPick')
  if (!files) return
  const main = el('section', '')
  main.id = 'binConvert'
  const side = el('div', '')
  const preview = el('div', '')
  const foot = el('div', '')
  const source = select(files.map((s, i) => [i, s]))
  const summary = el('small', '')
  const sample = el('pre', '')
  const detail = el('small', '')
  const info = el('span', '')
  const meter = el('progress', '')
  const format = select([
    ['tab', conversionLabel('TXT · 制表符', "TXT · Tab-separated")],
    ['csv', conversionLabel('CSV · 逗号', "CSV · Comma-separated")],
    ['space', conversionLabel('TXT · 空格', "TXT · Space-separated")],
    ['lines', conversionLabel('TXT · 每个值一行', "TXT · One value per line")],
  ])
  const digits = select([
    ['0', conversionLabel('完整精度', "Full precision")],
    ...Array.from({ length: 10 }, (_, i) => [String(i + 1), i + 1 + conversionLabel(' 位有效数字', " significant digits")]),
  ])
  const interval = el('input', '')
  interval.type = 'number'
  interval.min = interval.value = '1'
  interval.max = '1000000'
  const sign = select([
    ['record', conversionLabel('按记录，缺失时还原为正', "As recorded; cathodic positive if absent")],
    ['cathodic', conversionLabel('还原为正', "Cathodic positive")],
    ['anodic', conversionLabel('氧化为正', "Anodic positive")],
  ])
  sign.value = $('options').elements.currentSign.value || 'record'
  const boxes = {}
  const contents = el('div', '')
  for (const [id, label] of Object.entries({
    memo: conversionLabel('文件信息', "File information"),
    parameters: conversionLabel('实验参数', "Experiment parameters"),
    results: conversionLabel('重新分析', "Reanalyse"),
    data: conversionLabel('数值表', "Data table"),
  })) {
    const field = el('label', label)
    const input = el('input', '')
    input.type = 'checkbox'
    input.checked = id !== 'results'
    input.id = 'convert-' + id
    field.prepend(input)
    contents.append(field)
    boxes[id] = input
  }
  function field(title, input, id) {
    const label = el('label', title)
    input.id = 'convert-' + id
    label.append(input)
    return label
  }
  const direction = field(conversionLabel('原始正电流', "Original positive current"), sign, 'sign')
  const hint = el('small', '')
  const run = btn(conversionLabel('选择输出目录并转换…', "Choose output folder and convert…"), start)
  const pick = btn(conversionLabel('重新选取…', "Select files again…"), convertBin)
  const stop = btn(conversionLabel('停止', "Stop"), () => {
    cancelling = true
    stop.disabled = true
    info.textContent = conversionLabel('完成当前文件后停止', "Stop after the current file finishes")
  })
  run.className = 'primary'
  stop.hidden = meter.hidden = true
  meter.max = files.length
  sample.setAttribute('aria-label', conversionLabel('转换预览', "Conversion preview"))
  info.setAttribute('role', 'status')
  let revision = 0
  let running = false
  let cancelling = false
  function options() {
    return {
      separator: format.value,
      digits: Number(digits.value),
      interval: boxes.data.checked ? Number(interval.value) : 1,
      currentSign: sign.value,
      ...Object.fromEntries(Object.entries(boxes).map(([key, box]) => [key, box.checked])),
    }
  }
  function refresh() {
    if (running) return
    const token = ++revision
    const opts = options()
    direction.hidden = !opts.results
    format.disabled = interval.disabled = digits.disabled = !opts.data
    hint.textContent = opts.results
      ? conversionLabel('全量原始数据重新计算。电流曲线按方法寻峰，其他通道列出极值。', "Recalculate from all original data points. Find peaks in current traces according to the method; report extrema for other channels.")
      : conversionLabel('按文件原始电位和电流输出，保留已解析的通道。不套用 RHE 或 iR 校正。', "Export original recorded potentials and currents in parsed channels. Do not apply RHE conversion or iR correction.")
    const empty = !Object.values(boxes).some((b) => b.checked)
    run.disabled = empty || !interval.checkValidity() || opts.interval < 1
    info.textContent = empty
      ? conversionLabel('请至少选择一项', "Select at least one item")
      : run.disabled
        ? conversionLabel('请填写 1 至 1000000 的整数', "Enter an integer from 1 to 1000000")
        : conversionLabel('共 ', "Total: ") + files.length + conversionLabel(' 个文件 · 新建子目录保存', " files · Saved in a new subfolder")
    sample.textContent = run.disabled ? '' : conversionLabel('正在生成预览…', "Generating preview…")
    summary.textContent = detail.textContent = ''
    if (run.disabled) return
    setTimeout(async () => {
      if (token !== revision || !main.isConnected || running) return
      try {
        const response = await api('convertPreview', { index: source.selectedIndex, options: opts })
        if (token !== revision || running) return
        const { method, channels, rows, output, warning, text } = response
        summary.textContent =
          method +
          ' · ' +
          channels +
          conversionLabel(' 条曲线 · ', " traces · ") +
          rows +
          conversionLabel(' 行原始数据', " original data rows") +
          (opts.data ? ' → ' + output + conversionLabel(' 行', " rows") : '')
        sample.textContent = text
        detail.textContent =
          warning ||
          (opts.data && (opts.interval > 1 || opts.digits)
            ? conversionLabel('取点或舍入会损失细节，定量计算建议使用原始 BIN。', "Subsampling or rounding loses detail. Use the original BIN for quantitative analysis.")
            : conversionLabel('仅预览开头几行。每份 BIN 生成一个文件，另附转换清单。', "Only the first rows are previewed. Each BIN creates one file, plus a conversion manifest."))
      } catch (err) {
        if (token === revision && !running) {
          sample.textContent = err.message
          detail.textContent = conversionLabel('此文件无法预览。转换时会记录失败原因并继续处理其余文件。', "This file cannot be previewed. Conversion records the failure and proceeds to the remaining files.")
        }
      }
    }, 160)
  }
  side.append(
    el('strong', conversionLabel('输出内容', "Output contents")),
    contents,
    field(conversionLabel('格式', "Format"), format, 'format'),
    field(conversionLabel('精度', "Precision"), digits, 'digits'),
    field(conversionLabel('每 N 点取 1 点', "Keep every Nth point"), interval, 'interval'),
    direction,
    hint,
  )
  preview.append(field(conversionLabel('预览', "Preview"), source, 'source'), summary, sample, detail)
  foot.append(pick, info, meter, stop, run)
  main.append(side, preview, foot)
  main.oninput = refresh
  dialog(conversionLabel('批量转换 BIN', "Batch BIN conversion"), [main])
  refresh()

  async function start() {
    if (running || run.disabled) return
    const opts = options()
    running = run.disabled = pick.disabled = true
    const controls = [...main.querySelectorAll('input, select')]
    controls.forEach((input) => (input.disabled = true))
    let folder
    try {
      folder = await api('convertBegin', opts)
    } finally {
      if (!folder) {
        running = run.disabled = pick.disabled = false
        controls.forEach((input) => (input.disabled = false))
        refresh()
      }
    }
    if (!folder) return
    run.hidden = pick.hidden = true
    meter.hidden = stop.hidden = false
    meter.value = 0
    sample.textContent = ''
    detail.textContent = folder
    summary.textContent = conversionLabel('正在转换', "Converting")
    const messages = []
    let final
    try {
      while (meter.value < files.length && !cancelling && $('box').open && main.isConnected) {
        info.textContent = meter.value + ' / ' + files.length + ' · ' + files[meter.value]
        const row = await api('convertStep')
        meter.value = row.index
        const message =
          row.source + '  →  ' + (row.output || row.state) + (row.comment ? '\n  ' + row.comment : '')
        messages.push(message)
        sample.textContent = messages.slice(-14).join('\n')
        sample.scrollTop = sample.scrollHeight
      }
    } finally {
      final = await api('convertFinish')
      if ($('box').open && main.isConnected) {
        summary.textContent =
          conversionLabel('成功 ', "Succeeded: ") + final.ok + conversionLabel(' 份 · 失败 ', " · Failed: ") + final.failed + conversionLabel(' 份 · 跳过 ', " · Skipped: ") + final.skipped + conversionLabel(' 份', " files")
        info.textContent = conversionLabel('详情见「转换清单.csv」', "See the conversion manifest (转换清单.csv) for details")
        sample.textContent = messages.join('\n')
        sample.scrollTop = 0
        meter.hidden = stop.hidden = true
        foot.append(
          btn(conversionLabel('转换另一批…', "Convert another batch…"), convertBin),
          btn(conversionLabel('完成', "Done"), () => $('box').close()),
        )
      }
    }
  }
}

// CHI exchange is a separate, narrow path: no plotted/smoothed data, no
// direct BIN writing, no replacement of the original file or instrument run.
function chiExchangeAvailable() {
  const ids = checked()
  return !playing && ids.length === 1 && ['CV', 'LSV', 'i-t', 'IMP'].includes(files[ids[0]]?.[4])
}
async function exportChiCvDialog(back = tools) {
  if (!chiExchangeAvailable())
    throw Error(conversionLabel(
      '请先结束采集或回放，再单独选中一条原始 CV、LSV、i–t 或 EIS (IMP)。',
      'Finish acquisition or playback, then select exactly one original CV, LSV, i–t or EIS (IMP) trace.'))
  const ids = checked()
  const preview = await api('chiExportPreview', { ids })
  if (!preview) return
  const direct = preview.direct
  const action = direct
    ? conversionLabel('确认原始记录并另存 TXT…', 'Confirm original record and save TXT…')
    : conversionLabel('确认原始记录，选择原厂模板并导出…', 'Confirm original record, choose CHI template and export…')
  const choose = btn(action, async () => {
    if (!chiExchangeAvailable() || checked().join() !== ids.join())
      throw Error(conversionLabel('所选数据已改变，请重新打开本对话框。', 'Selection changed; reopen this dialog.'))
    choose.disabled = true
    try {
      const result = await api('chiExport', { ids, token: preview.token })
      if (result == null || result === '已取消') {
        status(conversionLabel('已取消 CHI TXT 交换', 'CHI TXT exchange cancelled'))
        return
      }
      $('box').close()
      status(result)
    } finally {
      choose.disabled = false
    }
  })
  choose.className = 'primary'
  const heading = direct
    ? conversionLabel('CHI TXT 交换 · 原始双列', 'CHI TXT exchange · Original columns')
    : conversionLabel('CHI TXT 交换 · 需匹配模板', 'CHI TXT exchange · Matching template required')
  const details = direct ? [
    el('p', conversionLabel('已从原始记录核对以下参数，无需再次选择模板。', 'The following settings were checked against the source. No external template is needed.')),
    el('pre', preview.conditions),
  ] : [
    el('p', conversionLabel(
      '仅导出所选完整原始 CV 或 IMP，不应用参比换算、面积归一化或分析处理。须提供逐点原始坐标和实验条件一致的原厂 TXT 模板。不会覆盖原始文件，也不直接写入 BIN。',
      'Export the selected complete CV or IMP without reference conversion, area normalization or analysis processing. A matching original CHI TXT template with the same conditions and raw point-by-point coordinates is required. Files are not overwritten; BIN is not written directly.')),
    el('p', conversionLabel(
      'CHI660E 21.02 已读回一份 1,200 点合成 CV。EIS 已核对一份原厂 60 点 Imp FT 数据。原厂重导出会以首末频点替代原设频率上下限，请保留 VLT。',
      'CHI660E 21.02 read back one 1,200-point synthetic CV. EIS is restricted to the verified 60-point Imp FT template layout. CHI re-export uses the first and last recorded frequencies as limits. Keep the original VLT record.')),
  ]
  const warning = preview.usb
    ? conversionLabel(preview.warning, preview.warningEn)
    : direct ? conversionLabel(preview.warning, 'Only the original two columns are exported. No reference conversion, area scaling, sign changes, cropping or processing are applied. Paths, notes and stale results are removed. Tested with single-channel examples in CHI 21.02. Keep the VLT. No BIN will be written.') : preview.warning
  dialog(heading, [
    el('strong', preview.name),
    el('p', preview.method + ' · ' + preview.points + conversionLabel(' 个原始点', ' original points')),
    ...details,
    el('p', warning),
    choose,
    btn(conversionLabel('返回', 'Back'), typeof back === 'function' ? back : tools),
  ])
}
