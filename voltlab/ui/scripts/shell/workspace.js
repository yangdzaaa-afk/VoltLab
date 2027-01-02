'use strict'

// Explicit presentation strings only; isolated controller tests default to Chinese.
const workspaceLabel = (zh, en) => typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)
const desk = (() => {
  const icons = {
    copyChart: 'M9 9h12v12H9zM5 16H3V3h13v2M11 17l3-4 2 2 3-3',
    annotate: 'M5 7V4h14v3M12 4v16M8 20h8',
    enlarge: 'M15.5 15.5L21 21M10 18a8 8 0 1 0 0-16 8 8 0 0 0 0 16M6 10h8m-4-4v8',
    translate: 'M12 2v20M8 6l4-4 4 4M8 18l4 4 4-4M2 12h20M6 8l-4 4 4 4m12-8 4 4-4 4',
    previousRange: 'M9 5l-6 6 6 6M3 11h11c5 0 7 3 7 8',
    fullRange: 'M3 9V3h6m6 0h6v6M3 15v6h6m6 0h6v-6M7 15l3-4 3 2 4-4',
    wave: 'M2 15h3l4-11 6 16 4-10 3 5',
    curve: 'M3 3v18h18M5 16l4-5 3 2 6-8h3',
    quant: 'M4 20V4m0 16h17M6 17L20 5M9 12h.1m4 .5h.1m4-6h.1',
    circuits: 'M2 12h3l2-4 3 8 3-8 3 8 2-4h4M4 5h16M4 19h16',
    cvSim: 'M2 14c3 0 4-10 9-10 4 0 2 8 11 8M22 12c-3 0-5 8-10 8s-3-6-10-6',
    all: 'M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z',
    gridOpen: 'M3 4h18v16H3zM3 9h18M3 14h18M9 9v11M15 9v11',
    editSignal: 'M3 5h8m4 0h6M3 12h3m4 0h11M3 19h11m4 0h3M11 3v4M7 10v4M17 17v4',
    focus: 'M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5',
    series: 'M4 5h16M4 12h16M4 19h16M8 3v4m4 3v4m4 3v4',
    batchFiles: 'M3 5h11v11H3zM8 19h10V9m-7 13h10V12',
    watch: 'M2 6h8l2 2h10v12H2zM8 14h2l2-3 2 6 2-3h2',
    reuseTrial: 'M3 8h8M15 8h6M3 16h3M10 16h11M11 5v6h4V5H11ZM6 13v6h4v-6H6Z',
    connect: 'M10 7l2-2a5 5 0 1 1 7 7l-3 3m-2 2-2 2a5 5 0 1 1-7-7l3-3M8 16l8-8',
    bring: 'M3 19V5h7l2 3h9v3M3 19l3-8h16l-3 8H3',
    importMacro: 'M9 6l-6 6 6 6m6-12 6 6-6 6M14 4l-4 16',
    batchHistory: 'M3 11a9 9 0 1 1 2 7M3 5v6h6m3-4v6l4 2',
    matchQueue: 'M4 4h9M4 11h7M4 18h5M14 9v11l8-5.5z',
    showValues: 'M9 4H4v5m11-5h5v5M4 15v5h5m11-5v5h-5',
    raw: 'M3 17l4-4 3 2 6-9 5 2',
    ssfSweep: 'M3 3v17h18M6 13l7-7 6 4M6 16l6-5 7 4',
    ssfHold: 'M3 3v17h18M6 6v6h6V8h7M6 15h9v-3h4',
    chargeTime: 'M3 4v16h18M6 16c3-7 7-9 14-11M10 12v5m5-8v8m5-10v10',
    pulseCharge: 'M3 3v17h18M6 17L20 6M6 17l14-5M11 13V7h5',
    pulsePairs: 'M3 3v17h18M5 7h3V4h3v3h9M5 13h9v4h3v-4h3',
    netCharge: 'M3 3v17h18M6 6l5 5 4-2 5 6M6 12l5 4 4-1 5 3',
    currentRatio: 'M3 3v17h18M6 5c1 8 5 10 14 10M13 10l6-6m-6 1h.3m5.4 4h.3',
    fourier: 'M3 20h18M6 17V5m4 12V9m4 8V3m4 14v-5',
    autopeak: 'M2 19h4c4 0 3-15 7-15s1 13 9 13M13 10v2m0 4v2',
    manual: 'M3 17L21 6M3 17h5m-5 0v-5m18-6h-5m5 0v5M9 17c3-11 5 0 8-6',
    window: 'M3 16l18-3M4 15c4 0 6-10 9-10s3 7 7 8M4 18v2m16-4v2',
    tafel: 'M3 4v16h18M6 16L20 6M5 12l6-2m3 4 5-2',
    special: 'M3 4v16h18M6 16L20 5M6 13h.5m4 1h.5m3-6h.5m5 1h.5',
    corrosion: 'M2 4l7 7 3 9 3-9 7-7M12 4v4',
    cap: 'M2 12h7m6 0h7M9 5v14m6-14v14',
    transform: 'M3 15l6-6-6-6m18 6-6 6 6 6M5 20L19 4',
    bode: 'M3 4v16h18M4 7h7l9 10',
    negative: 'M2 5c8 0 7 14 11 14s3-14 9-14',
    phase: 'M2 18c6 0 7-13 11-13s3 13 9 13',
    eis: 'M3 18a9 9 0 0 1 18 0M3 18h18',
  }
  const aliases = { cvmodel: 'cvSim', circuit: 'circuits', report: 'quant' }
  function icon(name) {
    const path = icons[aliases[name] || name]
    if (!path) return ''
    return (
      '<svg aria-hidden="true" class="deskIcon" stroke="currentColor" fill="none" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.75" viewBox="0 0 24 24"><path d="' +
      path +
      '"/></svg>'
    )
  }
  function decorate(b, name = b.id) {
    if (!b.querySelector('svg')) b.insertAdjacentHTML('afterbegin', icon(name))
  }
  function groupInputs(keys, values) {
    const box = $('inputs'),
      extra = el('details', '')
    extra.id = 'extraSettings'
    const summary = el('summary', workspaceLabel('更多采集参数', "More acquisition parameters"))
    extra.append(summary)
    const captions = []
    for (const k of keys) {
      const n = $('field_' + k)
      // Keep the legacy field for serialization. Never turn an imported
      // disconnected plan into an active one by hiding or resetting it.
      if (tech === 'step' && k === 'electrode' && n.value === 'on') {
        n.parentElement.hidden = true
        continue
      }
      n.autocomplete = 'off'
      if (n.tagName === 'INPUT' && !['steps', 'sequence', 'currents'].includes(k)) n.spellcheck = false
      if (
        ![
          'auto',
          'aux',
          'scales',
          'bias',
          'electrode',
          'gain',
          'avgHigh',
          'avgLow',
          'n1',
          'n2',
          'n3',
          'n4',
          'n5',
        ].includes(k)
      )
        continue
      const wrap = n.parentElement
      extra.append(wrap)
      if (String(n.value) !== String(defs[k][1])) extra.open = true
      captions.push(fieldName(tech, k).split(' /')[0])
    }
    if (extra.childElementCount > 1) {
      const label = el('small', captions.slice(0, 3).join(' · ') + (captions.length > 3 ? ' …' : ''))
      summary.append(label)
      box.append(extra)
    }
    const hidden = $('basis').parentElement
    hidden.hidden = !keys.some((k) =>
      [
        'ei',
        'ef',
        'el',
        'eh',
        'e1',
        'e2',
        'e3',
        'e4',
        'steps',
        'sequence',
        'peak',
        'deposit',
        'clean',
      ].includes(k),
    )
    $('form').scrollTop = 0
  }
  function resultsOnly(on) {
    const ok = on && view === 'curve'
    $('analyze').classList.toggle('reading', ok)
    $('resultTab').classList.toggle('selected', ok)
    $('analysisTab').classList.toggle('selected', !ok && $('styleForm').hidden)
    $('analyze').scrollTop = 0
  }
  async function values() {
    const paged = axes?.stages?.paged && $('notes').querySelector('.stageStats')
    const items = Array.from($('notes').children)
    const list = el('div', '')
    list.id = 'resultSheet'
    for (const item of paged ? [] : items) {
      const copy = item.classList.contains('stageStats') && axes?.stages
        ? stagePanel.full(axes.stages)
        : item.cloneNode(true)
      for (const n of copy.querySelectorAll('button')) n.remove()
      list.append(copy)
    }
    if (!items.length) list.append(el('p', $('notes').innerText || workspaceLabel('当前还没有可显示的结果', "No results available")))
    const copy = btn(paged ? workspaceLabel('复制本页', "Copy this page") : workspaceLabel('复制结果', "Copy results"), async () => {
      const data = list.innerText.trim()
      try {
        await navigator.clipboard.writeText(data)
      } catch {
        const area = el('textarea', '')
        area.value = data
        $('box').append(area)
        area.select()
        const ok = document.execCommand('copy')
        area.remove()
        if (!ok) throw Error(workspaceLabel('复制失败，请选中文本后按 Ctrl+C', "Copy failed; select the text and press Ctrl+C"))
      }
      text('feedback', workspaceLabel('已复制', "Copied"))
    })
    if (paged) {
      const page = stagePanel.pages(axes.stages, list, copy)
      dialog(workspaceLabel('分段响应', "Segmented response"), [page.nav, list, copy])
      return page.load()
    }
    dialog($('resultTitle').textContent || workspaceLabel('分析结果', "Analysis results"), [list, copy])
  }
  function catalog() {
    const input = el('input', '')
    input.type = 'search'
    input.id = 'methodQuery'
    input.placeholder = uiLanguage.label('输入方法名或缩写，例如 方波、SWV', 'Search by name or code, e.g. SWV / 方波')
    const library = el('div', '')
    library.id = 'methodLibrary'
    for (const [group, items] of Object.entries(groups)) {
      const block = el('section', '')
      block.append(el('h2', uiLanguage.groupName(group)))
      for (const [key, title] of items) {
        const b = btn('', () => {
          $('box').close()
          pick(key)
        })
        b.append(el('b', code(key)), el('span', uiLanguage.methodName(key, title)))
        b.dataset.search = uiLanguage.methodSearch(key, title, code(key))
        b.classList.toggle('current', tech === key)
        block.append(b)
      }
      library.append(block)
    }
    const empty = el('p', uiLanguage.label('没有匹配的方法', 'No matching methods'))
    empty.hidden = true
    function lookup() {
      const term = input.value.trim().replace(/[ _-]/g, '').toLowerCase()
      for (const b of library.querySelectorAll('button'))
        b.hidden = !b.dataset.search.includes(term)
      for (const box of library.children) box.hidden = !box.querySelector('button:not([hidden])')
      empty.hidden = !!library.querySelector('button:not([hidden])')
    }
    input.oninput = lookup
    input.onkeydown = (e) => {
      if (e.key === 'Enter' && !e.isComposing) {
        e.preventDefault()
        library.querySelector('button:not([hidden])')?.click()
      }
    }
    dialog(uiLanguage.label('实验方法', 'Experimental methods'), [input, library, empty])
    input.focus()
  }
  function attach() {
    for (const n of document.querySelectorAll('button[id]')) if (icons[n.id]) decorate(n)
    for (const n of document.querySelectorAll('header button'))
      if (!n.title) n.title = n.textContent.trim()
    bind('resultTab', () => {
      panel(false)
      resultsOnly(true)
    })
    bind('showValues', values)
    document.addEventListener('keydown', (e) => {
      if (e.defaultPrevented || e.isComposing || document.querySelector('dialog[open]')) return
      if (e.key === 'Escape' && document.body.classList.contains('focus')) {
        $('focus').click()
        return
      }
      if (playing) return
      const id = e.altKey
        ? { 1: 'wave', 2: 'curve' }[e.key]
        : e.ctrlKey
          ? { o: 'open', k: 'all', enter: view === 'wave' ? 'enqueue' : null }[e.key.toLowerCase()]
          : null
      if (id) {
        e.preventDefault()
        $(id).click()
      }
    })
  }
  return { icon, decorate, groupInputs, resultsOnly, values, catalog, attach }
})()
