'use strict'

// Explicit presentation strings only; isolated controller tests default to Chinese.
const guideLabel = (zh, en) => typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)

const helpDesk = (() => {
  let topics, byId
  let category = '',
    current = '',
    active = '',
    revision = 0
  let loading = null, loadedLanguage = '', loadingLanguage = ''
  const drafts = new Map()
  const categories = ['使用帮助', '实验方法', '公式试算']
  const labels = ['使用', '方法', '试算']
  const englishCategories = ['Help', 'Methods', 'Calculations']
  const categoryLabel = key => guideLabel(key, englishCategories[categories.indexOf(key)] || key)
  const extraSearch = {
    reference: 'reference electrode calomel hydrogen electrode pH potential shift resistance signs',
    peaks: 'peak height peak area diffusion half peak potential',
    projects: 'workspace save project multiple windows draft',
    record: 'history pause save archive recovery marks VLT stage snapshot retention temporary data',
    tables: 'data table condition comparison conversion current range channel CHI CV TXT BIN template exchange',
    capture: 'reception monitor USB workstation connection acquisition',
    simulation: 'simulation models scan rate mechanism',
    impedance: 'impedance fit equivalent circuit magnitude phase',
    plots: 'figure axes labels legend annotation compare Origin OPJU Orglab native project export',
    processing: 'edit points baseline processing crop',
    batch: 'batch macro sequence playback',
    about: 'version shortcuts',
  }
  const phrases = {
    reference: 'SCE Ag/AgCl 甘汞 氯化银 SHE 标准氢电极 可逆氢电极 总偏移 电阻 正负号',
    peaks: '峰高 峰面积 Ep ip 波高 高斯 扩散 半峰电位 计时',
    projects: '工作区 保存 项目 文件 VLPROJ 多窗口 草稿 项目另存为 Ctrl+S Ctrl+N',
    record: '历史 暂停 保存 VLT TMP 存档 标记',
    tables: '灵敏度 字段 量程 原始数据 csv 通道',
    capture: '跟随 VLRX 文件 USB 工作站 连接 采集',
    simulation: 'SIM 模型 多扫速 机理',
    impedance: 'EIS IMP Nyquist Bode 虚部 相位 拟合 电路',
    'method-eis': 'EIS 阻抗谱',
    'method-ocp': 'OCP 开路',
    'calc-randles': 'Randles Sevcik RS 循环伏安',
    'calc-anson': '安森 电量',
    'calc-levich': '旋转电极 RDE',
    'calc-cottrell': '科特雷尔 计时电流',
    about: '版本号 快捷键',
  }
  const methodsFor = { IMP: 'eis', OCPT: 'ocp', 'I-T': 'it' }
  const modeTopic = {
    autopeak: 'peaks',
    manual: 'peaks',
    window: 'peaks',
    table: 'tables',
    cvmodel: 'simulation',
    report: 'quant',
    bode: 'impedance',
    phase: 'impedance',
    eis: 'impedance',
    circuit: 'impedance',
    tafel: 'method-tafel',
    corrosion: 'method-tafel',
    transform: 'processing',
    special: 'plots',
    cap: 'reference',
  }
  const norm = (s) =>
    s
      .normalize('NFKD')
      .replace(/[\u0300-\u036f\s\-–_]/g, '')
      .toLowerCase()

  function context() {
    if (!$('projectMenu').hidden || document.activeElement === $('project')) return 'projects'
    if ($('box').open) {
      const title = $('title').textContent
      if (/数据表|条件对照|转换|原厂设置|CHI CV TXT|data table|conditions|conversion|CHI settings/i.test(title)) return 'tables'
      if (/接收|监测|reception|monitor/i.test(title)) return 'capture'
      if (/标记|恢复|历史|阶段快照|归档|marks|recover|history|stage snapshot|retention/i.test(title)) return 'record'
      if (/批量|宏|序列|配对|batch|macro|sequence|match/i.test(title)) return 'batch'
      if (/图形|坐标|标注|比较|图例|导出格式|OPJU|figure|axis|axes|annotation|compare|legend|export formats/i.test(title)) return 'plots'
      if (/改点|处理|基线|采样点|裁剪|edit points|processing|baseline|sample points|crop/i.test(title)) return 'processing'
    }
    if ($('cvBox').open) return 'simulation'
    if ($('eisBox').open) return 'impedance'
    if ($('quantBox').open) return 'quant'
    if (['kind', 'temp', 'ph', 'area', 'offset', 'basis'].includes(document.activeElement?.id))
      return 'reference'
    if (signalInput.active) return 'capture'
    if (playing) return 'record'
    if (view === 'wave') return 'method-' + tech
    if (!$('styleForm').hidden) return 'plots'
    const m = files[checked()[0]]?.[4]?.toUpperCase()
    return modeTopic[$('mode').value] || (m ? 'method-' + (methodsFor[m] || m.toLowerCase()) : 'start')
  }

  function sections(main, title, body) {
    main.append(el('h3', title), el('p', body))
  }

  function formula(text) {
    const p = el('div', '')
    p.className = 'guideEquation'
    const parts = text.split(/([A-Za-zΔτ])([\u4e00-\u9fff]+)/gu)
    p.append(parts[0])
    for (let i = 1; i < parts.length; i += 3) {
      // A Chinese word after a variable names the stage, except in phrases about timing.
      p.append(parts[i], el('sub', parts[i + 1]), parts[i + 2])
    }
    return p
  }

  function calculator(main, rule) {
    main.append(formula(rule.expression), el('p', rule.condition))
    const fields = el('div', '')
    fields.className = 'estimateFields'
    const output = el('div', '')
    output.id = 'estimateResult'
    output.setAttribute('aria-live', 'polite')
    const hint = el('p', guideLabel('试算使用下方数值，与实验参数、曲线和保存记录相互独立。', "The calculation uses the values below, independently of experiment parameters, curves and saved records."))
    const refs = []
    for (const field of rule.fields) {
      const label = el('label', '')
      const input = el('input', '')
      input.name = field.key
      input.value = drafts.get(rule.key)?.[field.key] ?? field.example
      input.autocomplete = 'off'
      const wording = field.label + (field.unit ? ' / ' + field.unit : '')
      label.append(el('span', wording), input)
      refs.push(input)
      fields.append(label)
    }
    let timer,
      request = 0
    function scheduleEstimate(ms = 140) {
      clearTimeout(timer)
      const ticket = ++request
      output.classList.remove('invalid')
      output.textContent = guideLabel('计算中…', "Calculating…")
      timer = setTimeout(async () => {
        if (!fields.isConnected) return
        const values = Object.fromEntries(refs.map((input) => [input.name, input.value]))
        try {
          const result = await api('estimate', { rule: rule.key, values })
          if (ticket !== request || !fields.isConnected) return
          const sample = refs.every((field, i) => field.value === rule.fields[i].example)
          const value = Number(result.value.toPrecision(7)) + ' ' + result.unit
          output.replaceChildren(
            el('span', (sample ? guideLabel('示例 · ', "Example · ") : guideLabel('试算 · ', "Calculation · ")) + rule.result),
            el('strong', value),
          )
          if (result.note) {
            // The only current generated equation note is a fixed, keyed AC
            // criterion. Keep the calculated ratio verbatim; do not translate
            // arbitrary backend or scientific data strings.
            const note = rule.key === 'ac' && guideLabel(false, true)
              ? result.note.replace('，请核对小振幅条件。', '; check the small-amplitude assumption.')
              : result.note
            output.append(el('small', note))
          }
        } catch (e) {
          if (ticket !== request || !fields.isConnected) return
          output.classList.add('invalid')
          output.textContent = guideLabel('',
            'Calculation invalid; check the inputs and units. Original message: ') + e.message
        }
      }, ms)
    }
    fields.oninput = () => {
      drafts.set(rule.key, Object.fromEntries(refs.map((input) => [input.name, input.value])))
      scheduleEstimate()
    }
    const reset = btn(guideLabel('恢复示例', "Restore example"), () => {
      drafts.delete(rule.key)
      refs.forEach((node, i) => {
        node.value = rule.fields[i].example
      })
      scheduleEstimate(0)
    })
    reset.id = 'estimateReset'
    const header = el('div', '')
    header.className = 'estimateHeader'
    header.append(el('h3', guideLabel('输入与单位', "Inputs and units")), reset)
    main.append(header, hint, fields, output)
    scheduleEstimate(0)
  }

  async function methodHelp(main, page, ticket) {
    main.append(formula(page.relation), el('p', page.note))
    if (view === 'wave' && page.id === 'method-' + tech) {
      const contextBox = el('div', '')
      contextBox.className = 'guideSetting'
      contextBox.append(el('h3', guideLabel('当前方案预览', "Current plan preview")))
      main.append(contextBox)
      try {
        const info = await api('guideSetting', row())
        if (ticket !== revision || !contextBox.isConnected) return
        const count = info.samples == null ? guideLabel('点数待定', "Point count pending") : info.samples.toLocaleString() + guideLabel(' 点', " points")
        const duration = info.duration == null ? guideLabel('用时待定', "Duration pending") : time(info.duration)
        contextBox.append(el('strong', [duration, count].filter(Boolean).join('　')))
        if (guideLabel(false, true) && (info.note || info.notes.length || info.warnings.length))
          contextBox.append(el('p', 'Generated plan details and warnings below retain their original Chinese text. Check them against the current design.'))
        if (info.note) contextBox.append(el('p', info.note))
        for (const n of [...info.notes, ...info.warnings]) contextBox.append(el('p', n))
      } catch (e) {
        const p = el('p', guideLabel('', 'Current plan unavailable. Original message: ') + e.message)
        p.className = 'error'
        contextBox.append(p)
      }
    }
  }

  function show(id) {
    const ticket = ++revision
    const page = byId.get(id)
    if (!page) return
    active = id
    const main = $('helpArticle')
    const label = page.page
      ? [page.displayGroup || page.group, guideLabel('CHI600E 手册第 ', "CHI600E manual, page ") + page.page + guideLabel(' 页', "")].join('　·　')
      : categoryLabel(page.category)
    main.replaceChildren(el('small', label), el('h2', page.title))
    main.dataset.topic = id
    const row = document.createElement('div')
    main.append(row)
    if (page.calculator) calculator(row, page.calculator)
    else if (page.relation) methodHelp(row, page, ticket)
    else for (const [title, body] of page.articles) sections(row, title, body)
    if (page.related?.length) {
      const links = el('div', '')
      links.className = 'guideLinks'
      for (const key of page.related) links.append(btn(byId.get(key).title, () => navigate(key)))
      main.append(el('h3', page.relation ? guideLabel('相关试算', "Related calculations") : guideLabel('相关内容', "Related topics")), links)
    }
    main.scrollTop = 0
    for (const node of $('helpList').querySelectorAll('button')) {
      node.classList.toggle('selected', node.dataset.topic === id)
      node.setAttribute('aria-current', String(node.dataset.topic === id))
    }
  }

  function list() {
    const query = norm($('helpSearch').value)
    const rows = !query
      ? topics.filter((t) => t.category === category)
      : topics
          .filter((t) => t.search.includes(query))
          .sort((a, b) => Number(norm(b.title).includes(query)) - Number(norm(a.title).includes(query)))
    const list = $('helpList')
    list.replaceChildren()
    for (const [i, b] of Array.from($('helpCategories').children).entries()) {
      b.classList.toggle('selected', !query && categories[i] === category)
    }
    let section
    for (const topic of rows) {
      const group = query ? topic.category : topic.displayGroup || topic.group
      if (group && group !== section) list.append(el('small', categoryLabel(group)))
      section = group
      const b = btn(topic.title, () => show(topic.id))
      b.dataset.topic = topic.id
      list.append(b)
    }
    if (!rows.length) {
      ++revision
      list.append(el('p', guideLabel('没有匹配内容', "No matching topics")))
      $('helpArticle').replaceChildren(
        el('p', guideLabel('试试方法缩写，如 SWV，或输入“标记”“参比”“扩散”等关键词。', "Try a method abbreviation such as SWV, or search for a topic such as marks, reference or diffusion.")),
      )
      $('helpArticle').dataset.topic = ''
      return
    }
    show(rows.some((r) => r.id === active) ? active : rows[0].id)
    list.querySelector('.selected')?.scrollIntoView({ block: 'nearest' })
  }

  function navigate(id) {
    active = byId.has(id) ? id : 'start'
    category = byId.get(active).category
    $('helpSearch').value = ''
    list()
  }

  async function load(language) {
    const fetched = await api('guide', {language})
    if (loadingLanguage !== language) return
    topics = fetched
    byId = new Map(topics.map((t) => [t.id, t]))
    for (const topic of topics) {
      const t = topic.calculator
      const fieldNames = t ? t.fields.map((x) => x.label + ' ' + x.unit) : []
      topic.search = norm(
        [
          topic.title,
          topic.searchAliases,
          phrases[topic.id],
          extraSearch[topic.id],
          topic.group,
          topic.code,
          topic.note,
          topic.relation,
          topic.articles?.flat().join(' '),
          t?.expression,
          t?.condition,
          ...fieldNames,
        ]
          .filter(Boolean)
          .join(' '),
      )
    }
    $('helpCategories').replaceChildren()
    labels.forEach((label, i) => {
      const tab = btn(label, () => navigate(topics.find((t) => t.category === categories[i]).id))
      tab.title = categories[i]
      $('helpCategories').append(tab)
    })
    loadedLanguage = language
  }
  function refreshCategories() {
    for (const [i, tab] of Array.from($('helpCategories').children).entries()) {
      tab.textContent = guideLabel(labels[i], englishCategories[i])
      tab.title = categoryLabel(categories[i])
    }
  }
  // A late help response must never cover a queue hand-off or a start confirmation.
  function queueActive() {
    return typeof deviceQueue !== 'undefined' && deviceQueue.active
  }
  function busy() {
    return $('helpWindow').open ||
      (queueActive() && (!playing || !signalInput.device || $('box').open)) ||
      ($('box').open && !!$('box').querySelector('.measurementReview, .confirmWiring'))
  }
  function exposeStop(dialogId, buttonId) {
    const button = $(buttonId)
    if (!button) return
    const record = playing && signalInput.device && signalInput.record
    button.hidden = !record
    button.onclick = null
    if (!record) return
    button.textContent = queueActive()
      ? guideLabel('停止序列', 'Stop sequence')
      : guideLabel('停止测量', 'Stop measurement')
    button.onclick = () => {
      const finish = $('finish')
      if (!$(dialogId).open || !playing || !signalInput.device || signalInput.record !== record ||
          finish.hidden || finish.disabled) return
      button.onclick = null
      // Use the same record-bound stop handler as the transport bar.
      finish.click()
      if ($(dialogId).open) $(dialogId).close()
    }
  }
  function transition() {
    if ($('helpWindow').open) $('helpWindow').close()
    for (const id of ['helpStop', 'boxStop']) {
      const button = $(id)
      if (button) {
        button.hidden = true
        button.onclick = null
      }
    }
  }
  async function open(id) {
    if (busy()) return
    const from = context()
    const language = guideLabel('zh-CN', 'en-navigation-preview')
    if (loadedLanguage !== language) {
      if (!loading || loadingLanguage !== language) {
        loadingLanguage = language
        loading = load(language).catch((e) => {
          if (loadingLanguage === language) {
            loading = null
            loadingLanguage = ''
          }
          throw e
        })
      }
      await loading
    }
    if (loadedLanguage !== language || guideLabel('zh-CN', 'en-navigation-preview') !== language) return
    refreshCategories()
    if (busy()) return
    exposeStop('helpWindow', 'helpStop')
    current = byId.has(from) ? from : 'start'
    $('helpWindow').showModal()
    navigate(id || current)
    $('helpSearch').focus()
  }
  function attach() {
    $('helpWindow').addEventListener('close', () => {
      ++revision
      drafts.clear()
      $('helpArticle').replaceChildren()
    })
    bind('helpOpen', () => open())
    bind('helpCurrent', () => navigate(current))
    bind('helpClose', () => $('helpWindow').close())
    bind('helpAbout', () => navigate('about'))
    $('helpSearch').oninput = () => {
      active = ''
      list()
    }
    $('helpSearch').onkeydown = (e) => {
      if (e.isComposing) return
      if (['ArrowDown', 'Enter'].includes(e.key)) {
        e.preventDefault()
        $('helpList').querySelector('button')?.focus()
      }
    }
    $('helpList').onkeydown = (e) => {
      if (!['ArrowDown', 'ArrowUp'].includes(e.key)) return
      e.preventDefault()
      const results = Array.from($('helpList').querySelectorAll('button'))
      const to = results.indexOf(document.activeElement) + (e.key === 'ArrowDown' ? 1 : -1)
      if (to < 0) $('helpSearch').focus()
      else if (results[to]) {
        results[to].focus()
        results[to].click()
      }
    }
    document.addEventListener(
      'keydown',
      (e) => {
        if (e.key === 'F1' && !e.isComposing) {
          e.preventDefault()
          e.stopPropagation()
          if (!e.repeat) guard(() => open())
        }
      },
      true,
    )
  }
  return { attach, open, transition, exposeStop }
})()
