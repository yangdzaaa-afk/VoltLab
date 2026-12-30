'use strict'

// These are window-local labels, not a claim about the file's original
// measurement date or its scientific provenance.
const libraryFilter = (() => {
  function label(row) {
    const received = row?.at(-1)?.sessionReceived
    return received === 'device' ? '本次设备采集' : received === 'offline' ? '本次离线接收' : ''
  }
  function matches(row, scope) {
    if (scope === 'received') return !!label(row)
    if (scope === 'other') return !label(row)
    return true
  }
  function apply() {
    const scope = $('libraryScope').value
    const query = $('filter').value.trim().toLowerCase()
    const lines = $('files').children
    let shown = 0, selectedHidden = 0
    const selection = new Set(checked())
    for (let i = 0; i < files.length; ++i) {
      const visible = matches(files[i], scope) && lines[i].textContent.toLowerCase().includes(query)
      lines[i].hidden = !visible
      if (visible) ++shown
      else if (selection.has(i)) ++selectedHidden
    }
    const status = $('libraryFilterStatus')
    status.hidden = shown === files.length && !query && scope === 'all'
    status.textContent = '显示 ' + shown + ' / ' + files.length + ' 条' +
      (selectedHidden ? ' · 图中仍有 ' + selectedHidden + ' 条已选曲线未显示于列表' : '')
  }
  function refresh(ids) {
    const scope = $('libraryScope')
    const count = files.filter((row) => !!label(row)).length
    scope.options[1].text = '本次接收 (' + count + ')'
    scope.options[2].text = '导入及其他 (' + (files.length - count) + ')'
    // Newly displayed curves (including live provisional rows) must remain
    // discoverable. A filter never silently deselects or changes a plot.
    if (!files.length || ids.some((i) => !matches(files[i], scope.value))) scope.value = 'all'
    apply()
  }
  return { label, apply, refresh }
})()
