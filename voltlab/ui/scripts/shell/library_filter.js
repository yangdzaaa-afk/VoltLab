'use strict'

// Explicit presentation strings only; isolated controller tests default to Chinese.
const filterLabel = (zh, en) => typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)

// These are window-local labels, not a claim about the file's original
// measurement date or its scientific provenance.
const libraryFilter = (() => {
  function label(row) {
    const received = row?.at(-1)?.sessionReceived
    return received === 'device' ? filterLabel('本次设备采集', "Device acquisition this session") : received === 'offline' ? filterLabel('本次离线接收', "Offline reception this session") : ''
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
    displayCounts(shown, selectedHidden)
  }
  function displayCounts(shown, hidden) {
    const status = $('libraryFilterStatus')
    const query = $('filter').value.trim().toLowerCase()
    const scope = $('libraryScope').value
    status.hidden = shown === files.length && !query && scope === 'all'
    status.textContent = filterLabel('显示 ', 'Showing ') + shown + ' / ' + files.length + filterLabel(' 条', ' traces') +
      (hidden ? filterLabel(' · 图中仍有 ', ' · Plot still includes ') + hidden + filterLabel(' 条已选曲线未显示于列表', ' selected traces hidden from the list') : '')
  }
  function scopeLabels() {
    const scope = $('libraryScope')
    const count = files.filter((row) => !!label(row)).length
    scope.options[1].text = filterLabel('本次接收 (', 'Received this session (') + count + ')'
    scope.options[2].text = filterLabel('导入及其他 (', 'Imported and other (') + (files.length - count) + ')'
    return scope
  }
  function localize() {
    scopeLabels()
    const lines = $('files').children
    const selected = new Set(checked())
    let shown = 0, hidden = 0
    for (let i = 0; i < files.length; i++) {
      if (!lines[i].hidden) shown++
      else if (selected.has(i)) hidden++
    }
    displayCounts(shown, hidden)
  }
  function refresh(ids) {
    const scope = scopeLabels()
    // Newly displayed curves (including live provisional rows) must remain
    // discoverable. A filter never silently deselects or changes a plot.
    if (!files.length || ids.some((i) => !matches(files[i], scope.value))) scope.value = 'all'
    apply()
  }
  return { label, apply, refresh, localize }
})()
