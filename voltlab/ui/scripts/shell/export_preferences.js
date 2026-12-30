'use strict'

// Explicit presentation strings only; isolated controller tests default to Chinese.
const exportLabel = (zh, en) => typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)

const exportLabels = () => ({
  opju: exportLabel('OPJU · Origin 原生可编辑绘图工程', 'OPJU · Origin project'),
  png: exportLabel('PNG · 图片', 'PNG · Image'),
  svg: exportLabel('SVG · 矢量图', 'SVG · Vector graphic'),
  pdf: exportLabel('PDF · 论文图', 'PDF · Publication figure'),
  xlsx: exportLabel('Excel · 数据及分析结果', 'Excel · Data and analysis results'),
})

// Native OPJU availability is decided by the backend, never inferred
// from a language choice or the existence of an export preference.
const exportNotes = settings => Object.values(settings.notes || {}).filter(x => typeof x === 'string' && x).map(note => el('p', note))
async function exportPreferenceSettings() {
  const settings = await api('readExportPreferences')
  const fields = Object.entries(exportLabels()).map(([id, title]) => {
    const node = el('input', '')
    node.type = 'checkbox'
    node.checked = settings.formats.includes(id)
    node.setAttribute('aria-label', title)
    const label = el('label', title + (settings.available.includes(id) ? '' : exportLabel('（待接入）', " (not available yet)")))
    label.prepend(node)
    return { id, node, label }
  })
  const save = btn(exportLabel('保存默认导出格式', "Save default export formats"), async () => {
    const formats = fields.filter(({ node }) => node.checked).map(({ id }) => id)
    if (!formats.length) throw Error(exportLabel('请至少选择一种默认导出格式', "Select at least one default export format"))
    const saved = await api('setExportPreferences', { formats })
    status(exportLabel('默认导出格式：', "Default export formats: ") + saved.formats.map((id) => id.toUpperCase()).join('、'))
    await exportPreferenceSettings()
  })
  const nodes = [
    el('p', exportLabel('“按设置导出”使用以下格式。可同时选择多种；当前每种格式分别选择保存位置。原有单格式导出及原始 VLT 入口仍然有效。', "Export defaults uses the following formats. Multiple formats may be selected; choose a save location for each. Individual exports and original VLT export remain available.")),
    ...fields.map(({ label }) => label),
    el('p', exportLabel(
      'OPJU 当前图导出可使用已验收的独立模板或本机可用的 Orglab；首次在 Origin 打开需要允许工程事件，才能生成原生图形。请以实际导出和重开验证为准。',
      'OPJU current-figure export uses a verified standalone template or an available local Orglab component. Origin must permit project events when first opening the file to create native graphs. Confirm support by actual export and reopening.')),
    ...exportNotes(settings),
    ...(settings.stageOpju && !settings.stageOpju.available ? [
      el('p', exportLabel('阶段 OPJU：', 'Stage OPJU: ') + settings.stageOpju.reason),
    ] : []),
    ...(settings.relatedOpju && !settings.relatedOpju.available ? [
      el('p', exportLabel('关联原图 OPJU：', 'Related source OPJU: ') + settings.relatedOpju.reason),
    ] : []),
    el('p', exportLabel('OPJU 为默认选择，PNG 不默认勾选。暂未接入的格式可以保留为偏好，但不会自动替换为其他格式。', "OPJU is selected by default; PNG is not. Unavailable formats may remain preferences, but are never silently replaced with other formats.")),
  ]
  for (const [format, reason] of Object.entries(settings.unavailable))
    nodes.push(el('p', exportLabel(reason, format.toUpperCase() + ' unavailable: ' + reason)))
  if (settings.warning) nodes.push(el('p', settings.warning))
  nodes.push(save, btn(exportLabel('返回工作台设置', "Back to workbench settings"), tools))
  dialog(exportLabel('默认导出格式', "Default export formats"), nodes)
}

let exportInProgress = false
const opjuPreflightPrefix = 'OPJU 导出前检查未通过：'

// Alternative formats are offered explicitly and for this export only. They
// never change the saved preferences or silently produce a different file.
function exportAlternativeButtons(available, action) {
  const labels = exportLabels()
  return ['png', 'svg', 'pdf', 'xlsx'].filter(fmt => available.includes(fmt)).map(fmt =>
    btn(exportLabel('本次另选：', 'Choose for this export: ') + labels[fmt], () => action([fmt])))
}
function exportChoiceDialog(title, nodes, formats, available, action) {
  if (formats.length) {
    nodes.push(btn(exportLabel('仅导出已选可用格式：', 'Export only selected available formats: ') + formats.map(fmt => fmt.toUpperCase()).join('、'), () => action(formats)))
  }
  const other = available.filter(fmt => fmt !== 'opju' && !(formats.length === 1 && formats[0] === fmt))
  if (other.length) {
    nodes.push(el('p', exportLabel('也可仅为本次另选格式，不修改默认设置。', 'You can also choose another format for this export without changing defaults.')))
    nodes.push(...exportAlternativeButtons(other, action))
  }
  nodes.push(btn(exportLabel('修改默认导出格式…', 'Change default export formats…'), exportPreferenceSettings))
  nodes.push(btn(exportLabel('返回当前图调整', 'Back to current figure'), () => $('box').close()))
  dialog(title, nodes)
}

function opjuPreflightDialog(reason, formats, available, completed, snapshot, related = false) {
  const nodes = [
    el('p', exportLabel('OPJU 未写入，也未打开保存位置选择。', 'No OPJU file was written and no save location was requested.')),
    el('p', exportLabel(reason, 'Details: ' + reason)),
    el('p', exportLabel('可以返回当前图调整图例、坐标或其他不受支持的图形设置，再尝试 OPJU；也可以明确选择其他格式。', 'You can return to the figure, adjust unsupported legend, axes or other figure settings, and retry OPJU; or explicitly choose another format.')),
  ]
  if (completed.length) nodes.push(el('p', exportLabel('此前已保存：', 'Previously saved: ') + completed.join('；')))
  if (related && available.includes('opju')) {
    nodes.push(btn(exportLabel('仅导出当前图 OPJU…', 'Export current figure OPJU only…'), async () => {
      $('box').close()
      await exportChosenFormats(['opju', ...formats.filter(fmt => fmt !== 'opju')], available, snapshot)
    }))
  }
  exportChoiceDialog(
    exportLabel('OPJU 当前图兼容性', 'OPJU compatibility for current figure'),
    nodes,
    formats.filter(fmt => fmt !== 'opju' && available.includes(fmt)),
    available,
    async choices => {
      $('box').close()
      await exportChosenFormats(choices, available, snapshot)
    },
  )
}

async function exportChosenFormats(formats, available = formats, expectedSnapshot = null, related = false) {
  if (exportInProgress) return
  exportInProgress = true
  const completed = []
  let current = null, p = null
  try {
    // Recheck the visible chart's export state at the time of the explicit
    // request. Use the same snapshot of chart/selection for every format.
    if ($('preferredExport').disabled) throw Error(exportLabel('请等待当前图更新完成后再导出', "Wait for the current figure to finish updating before exporting"))
    p = payload()
    if (expectedSnapshot !== null && JSON.stringify(p) !== expectedSnapshot)
      throw Error(exportLabel('当前图已变化，请确认图形后重新导出。', 'The current figure changed. Confirm the figure and export again.'))
    for (const format of formats) {
      current = format
      const reply = await api(format === "opju" && related ? "exportRelatedOpju" : format, p)
      if (reply === '已取消') {
        status((completed.length ? completed.join('；') + '；' : '') + exportLabel('已取消后续导出', "Remaining exports cancelled"))
        return
      }
      completed.push(format.toUpperCase() + '：' + reply)
    }
    status(completed.join('；'))
  } catch (e) {
    status((completed.length ? completed.join('；') + '；' : '') + e.message, true)
    // Only the backend's explicit preflight rejection guarantees that no
    // picker was opened. Do not present COM or disk failures as compatibility.
    if (current === 'opju' && typeof e.message === 'string' && e.message.startsWith(opjuPreflightPrefix)) {
      const remaining = formats.slice(formats.indexOf(current) + 1)
      opjuPreflightDialog(e.message.slice(opjuPreflightPrefix.length), remaining, available, completed, JSON.stringify(p), related)
    }
  } finally {
    exportInProgress = false
  }
}

async function preferredExport() {
  if (exportInProgress || $('preferredExport').disabled) return
  const settings = await api('readExportPreferences')
  if ($('preferredExport').disabled) return
  const formats = settings.formats.filter((fmt) => settings.available.includes(fmt))
  const missing = settings.formats.filter((fmt) => !settings.available.includes(fmt))
  if (missing.length || settings.warning) {
    const nodes = [
      el('p', exportLabel('已选格式：', "Selected formats: ") + settings.formats.map((fmt) => fmt.toUpperCase()).join('、')),
      ...missing.map((fmt) => el('p', (fmt.toUpperCase() + '：' + (settings.unavailable[fmt]
          ? exportLabel(settings.unavailable[fmt], 'Unavailable: ' + settings.unavailable[fmt])
          : exportLabel('当前不可用', 'Currently unavailable'))))),
    ]
    nodes.push(...exportNotes(settings))
    if (settings.warning) nodes.push(el('p', settings.warning))
    if (!formats.length) nodes.push(el('p', exportLabel('本次没有可直接导出的所选格式；不会自动生成其他文件。', "None of the selected formats are currently available. Other files will not be generated automatically.")))
    exportChoiceDialog(
      exportLabel('默认导出格式 · 当前能力提示', "Default export formats · Availability"),
      nodes, formats, settings.available,
      async choices => {
        $('box').close()
        await exportChosenFormats(choices, settings.available)
      },
    )
    return
  }
  // The current figure is still the default, including all other formats.
  // Offer related native graphs only for supported analysis modes and only
  // after the separately verified backend capability is explicitly available.
  const related = settings.relatedOpju
  if (formats.includes('opju') && related?.available && related.modes.includes($('mode').value)) {
    const snapshot = JSON.stringify(payload())
    const choose = async includeSource => {
      $('box').close()
      await exportChosenFormats(formats, settings.available, snapshot, includeSource)
    }
    const current = btn(exportLabel('仅当前图（默认）', 'Current figure only (default)'), () => choose(false))
    current.className = 'primary'
    dialog(exportLabel('导出 Origin 工程', 'Export Origin project'), [
      el('p', exportLabel('当前图默认单独导出。也可选择将关联原图和拟合图保存在同一个 OPJU；其他已选格式仅导出当前图。', 'Export the current figure by default. Optionally include the related source and fit as two native graphs in one OPJU; other selected formats export only the current figure.')),
      current,
      btn(exportLabel('包含关联原图', 'Include related source figure'), () => choose(true)),
      btn(exportLabel('返回当前图', 'Back to current figure'), () => $('box').close()),
    ])
    return
  }
  await exportChosenFormats(formats, settings.available)
}
