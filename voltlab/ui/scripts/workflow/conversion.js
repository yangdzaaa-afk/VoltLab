'use strict'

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
    ['tab', 'TXT · 制表符'],
    ['csv', 'CSV · 逗号'],
    ['space', 'TXT · 空格'],
    ['lines', 'TXT · 每个值一行'],
  ])
  const digits = select([
    ['0', '完整精度'],
    ...Array.from({ length: 10 }, (_, i) => [String(i + 1), i + 1 + ' 位有效数字']),
  ])
  const interval = el('input', '')
  interval.type = 'number'
  interval.min = interval.value = '1'
  interval.max = '1000000'
  const sign = select([
    ['record', '按记录，缺失时还原为正'],
    ['cathodic', '还原为正'],
    ['anodic', '氧化为正'],
  ])
  sign.value = $('options').elements.currentSign.value || 'record'
  const boxes = {}
  const contents = el('div', '')
  for (const [id, label] of Object.entries({
    memo: '文件信息',
    parameters: '实验参数',
    results: '重新分析',
    data: '数值表',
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
  const direction = field('原始正电流', sign, 'sign')
  const hint = el('small', '')
  const run = btn('选择输出目录并转换…', start)
  const pick = btn('重新选取…', convertBin)
  const stop = btn('停止', () => {
    cancelling = true
    stop.disabled = true
    info.textContent = '完成当前文件后停止'
  })
  run.className = 'primary'
  stop.hidden = meter.hidden = true
  meter.max = files.length
  sample.setAttribute('aria-label', '转换预览')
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
      ? '全量原始数据重新计算。电流曲线按方法寻峰，其他通道列出极值。'
      : '按文件原始电位和电流输出，保留已解析的通道。不套用 RHE 或 iR 校正。'
    const empty = !Object.values(boxes).some((b) => b.checked)
    run.disabled = empty || !interval.checkValidity() || opts.interval < 1
    info.textContent = empty
      ? '请至少选择一项'
      : run.disabled
        ? '请填写 1 至 1000000 的整数'
        : '共 ' + files.length + ' 个文件 · 新建子目录保存'
    sample.textContent = run.disabled ? '' : '正在生成预览…'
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
          ' 条曲线 · ' +
          rows +
          ' 行原始数据' +
          (opts.data ? ' → ' + output + ' 行' : '')
        sample.textContent = text
        detail.textContent =
          warning ||
          (opts.data && (opts.interval > 1 || opts.digits)
            ? '取点或舍入会损失细节，定量计算建议使用原始 BIN。'
            : '仅预览开头几行。每份 BIN 生成一个文件，另附转换清单。')
      } catch (err) {
        if (token === revision && !running) {
          sample.textContent = err.message
          detail.textContent = '此文件无法预览。转换时会记录失败原因并继续处理其余文件。'
        }
      }
    }, 160)
  }
  side.append(
    el('strong', '输出内容'),
    contents,
    field('格式', format, 'format'),
    field('精度', digits, 'digits'),
    field('每 N 点取 1 点', interval, 'interval'),
    direction,
    hint,
  )
  preview.append(field('预览', source, 'source'), summary, sample, detail)
  foot.append(pick, info, meter, stop, run)
  main.append(side, preview, foot)
  main.oninput = refresh
  dialog('批量转换 BIN', [main])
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
    summary.textContent = '正在转换'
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
          '成功 ' + final.ok + ' 份 · 失败 ' + final.failed + ' 份 · 跳过 ' + final.skipped + ' 份'
        info.textContent = '详情见「转换清单.csv」'
        sample.textContent = messages.join('\n')
        sample.scrollTop = 0
        meter.hidden = stop.hidden = true
        foot.append(
          btn('转换另一批…', convertBin),
          btn('完成', () => $('box').close()),
        )
      }
    }
  }
}
