'use strict'

const exportLabels = {
  opju: 'OPJU · Origin 原生可编辑绘图工程',
  png: 'PNG · 图片',
  svg: 'SVG · 矢量图',
  pdf: 'PDF · 论文图',
  xlsx: 'Excel · 数据及分析结果',
}

async function exportPreferenceSettings() {
  const settings = await api('readExportPreferences')
  const fields = Object.entries(exportLabels).map(([id, title]) => {
    const node = el('input', '')
    node.type = 'checkbox'
    node.checked = settings.formats.includes(id)
    node.setAttribute('aria-label', title)
    const label = el('label', title + (settings.available.includes(id) ? '' : '（待接入）'))
    label.prepend(node)
    return { id, node, label }
  })
  const save = btn('保存默认导出格式', async () => {
    const formats = fields.filter(({ node }) => node.checked).map(({ id }) => id)
    if (!formats.length) throw Error('请至少选择一种默认导出格式')
    const saved = await api('setExportPreferences', { formats })
    status('默认导出格式：' + saved.formats.map((id) => id.toUpperCase()).join('、'))
    await exportPreferenceSettings()
  })
  const nodes = [
    el('p', '“按设置导出”使用以下格式。可同时选择多种；当前每种格式分别选择保存位置。原有单格式导出及原始 VLT 入口仍然有效。'),
    ...fields.map(({ label }) => label),
    el('p', 'OPJU 为默认选择，PNG 不默认勾选。暂未接入的格式可以保留为偏好，但不会自动替换为其他格式。'),
  ]
  for (const reason of Object.values(settings.unavailable)) nodes.push(el('p', reason))
  if (settings.warning) nodes.push(el('p', settings.warning))
  nodes.push(save, btn('返回工作台设置', tools))
  dialog('默认导出格式', nodes)
}

let exportInProgress = false
async function exportChosenFormats(formats) {
  if (exportInProgress) return
  exportInProgress = true
  const completed = []
  try {
    // Recheck the visible chart's export state at the time of the explicit
    // request. Use the same snapshot of chart/selection for every format.
    if ($('preferredExport').disabled) throw Error('请等待当前图更新完成后再导出')
    const p = payload()
    for (const format of formats) {
      const reply = await api(format, p)
      if (reply === '已取消') {
        status((completed.length ? completed.join('；') + '；' : '') + '已取消后续导出')
        return
      }
      completed.push(format.toUpperCase() + '：' + reply)
    }
    status(completed.join('；'))
  } catch (e) {
    status((completed.length ? completed.join('；') + '；' : '') + e.message, true)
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
      el('p', '已选格式：' + settings.formats.map((fmt) => fmt.toUpperCase()).join('、')),
      ...missing.map((fmt) => el('p', (fmt.toUpperCase() + '：' + (settings.unavailable[fmt] || '当前不可用')))),
    ]
    if (settings.warning) nodes.push(el('p', settings.warning))
    if (formats.length) {
      nodes.push(btn('仅导出已选可用格式：' + formats.map((fmt) => fmt.toUpperCase()).join('、'), async () => {
        $('box').close()
        await exportChosenFormats(formats)
      }))
    } else nodes.push(el('p', '本次没有可直接导出的所选格式；不会自动生成其他文件。'))
    nodes.push(btn('修改默认导出格式…', exportPreferenceSettings))
    dialog('默认导出格式 · 当前能力提示', nodes)
    return
  }
  await exportChosenFormats(formats)
}
