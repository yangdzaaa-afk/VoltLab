'use strict'

// Presentation-only dictionary. Stable IDs and method codes are intentional:
// never walk arbitrary text, translate sample names, or rewrite data values.
const uiLanguage = (() => {
  const preview = 'en-navigation-preview'
  const controls = {
    project: ['项目', 'Project', '项目 · 新建、打开或保存整个工作区', 'New, open or save a project'],
    wave: ['实验设计', 'Experiment', '实验设计  Alt+1', 'Experiment design  Alt+1'],
    curve: ['数据分析', 'Analysis', '数据分析  Alt+2', 'Data analysis  Alt+2'],
    open: ['导入数据', 'Import', '导入数据  Ctrl+O', 'Import data  Ctrl+O'],
    load: ['打开方案', 'Open plan'],
    archive: ['历史记录', 'History'],
    quant: ['定量分析', 'Quantitation'],
    circuits: ['等效电路', 'Circuits'],
    cvSim: ['CV 模拟', 'CV simulation'],
    more: ['工具', 'Tools'],
    projectNew: ['新建项目', 'New project'],
    projectOpen: ['打开文件…', 'Open file…'],
    projectSave: ['项目另存为…', 'Save project as…'],
    dataHeading: ['数据与通道', 'Data & channels'],
    compareConditions: ['条件对照', 'Conditions'],
    clear: ['清空', 'Clear'],
    same: ['叠加同类', 'Overlay'],
    single: ['只看首条', 'First only'],
    panelsOpen: ['并排比较', 'Compare'],
    batchFiles: ['批量分析所选数据', 'Batch analysis'],
    reuseTrial: ['用原方案调参', 'Reuse plan'],
    experimentHeading: ['实验设置', 'Experiment settings'],
    all: ['全部方法', 'All methods', '全部实验方法  Ctrl+K', 'All experimental methods  Ctrl+K'],
    series: ['批量设置', 'Batch setup'],
    gridOpen: ['数据表', 'Data table'],
    sequenceHeading: ['实验序列', 'Sequence'],
    batchHistory: ['序列记录', 'Sequence history'],
    importMacro: ['导入宏', 'Import macro'],
    save: ['保存方案', 'Save plan'],
    matchQueue: ['配对回放', 'Match playback'],
    resultTab: ['结果', 'Results'],
    paperTab: ['图形设置', 'Figure settings'],
    showValues: ['查看全部', 'View all'],
    preferredExport: ['按设置导出…', 'Export defaults…'],
    bring: ['导入数据…', 'Import data…'],
    demo: ['查看 CV 示例', 'CV examples'],
    helpOpen: ['帮助', 'Help'],
    methodMore: ['更多', 'More'],
  }
  const methodNames = {
    cv: 'Cyclic voltammetry',
    lsv: 'Linear sweep voltammetry',
    scv: 'Staircase voltammetry',
    tafel: 'Tafel scan',
    dpv: 'Differential pulse voltammetry',
    npv: 'Normal pulse voltammetry',
    dnpv: 'Differential normal pulse voltammetry',
    swv: 'Square wave voltammetry',
    acv: 'AC voltammetry',
    shacv: 'Second harmonic AC voltammetry',
    ftacv: 'Fourier transform AC voltammetry',
    hmv: 'Hydrodynamic modulation voltammetry',
    it: 'Amperometric i–t',
    ca: 'Chronoamperometry',
    cc: 'Chronocoulometry',
    be: 'Controlled potential electrolysis',
    dpa: 'Differential pulse amperometry',
    ddpa: 'Double differential pulse amperometry',
    tpa: 'Triple pulse amperometry',
    ipad: 'Integrated pulsed amperometric detection',
    step: 'Multi-potential steps',
    ssf: 'Sweep and step functions',
    eis: 'AC impedance',
    impt: 'Impedance versus time',
    impe: 'Impedance versus potential',
    ocp: 'Open circuit potential',
    ecn: 'Electrochemical noise',
    cp: 'Chronopotentiometry',
    cpcr: 'Current ramp',
    istep: 'Multi-current steps',
    psa: 'Potentiometric stripping analysis',
  }
  const groupNames = {
    '扫描与脉冲': 'Sweep and pulse methods',
    '计时与电解': 'Time and electrolysis',
    '阻抗与噪声': 'Impedance and noise',
    '恒流与溶出': 'Galvanostatic and stripping',
  }

  let current = 'zh-CN'
  const label = (zh, en) => current === preview ? en : zh
  const methodName = (key, zh) => label(zh, methodNames[key] || zh)
  const groupName = (zh) => label(zh, groupNames[zh] || zh)
  function methodSearch(key, zh, originalCode) {
    // Both names remain searchable in either mode. Method code/value is not
    // localized; it continues to be the same CHI-compatible code.
    return [originalCode, zh, methodNames[key], key].filter(Boolean).join(' ')
      .replace(/[\s_-]/g, '').toLowerCase()
  }

  function replaceLabel(node, zh, en) {
    if (!node) return
    // Only direct known text nodes. Leave SVG icons, keyboard shortcuts,
    // nested inputs/options and unrelated runtime text untouched.
    const part = Array.from(node.childNodes).find(n =>
      n.nodeType === 3 && [zh, en].includes(n.nodeValue.trim()))
    if (!part) return
    part.nodeValue = part.nodeValue.replace(part.nodeValue.trim(), label(zh, en))
    if (current === preview) node.setAttribute('lang', 'en')
    else node.removeAttribute('lang')
  }

  function apply() {
    for (const [id, [zh, en, tipZh, tipEn]] of Object.entries(controls)) {
      const node = $(id)
      if (!node) continue
      replaceLabel(node, zh, en)
      if (tipZh && [tipZh, tipEn].includes(node.title)) node.title = label(tipZh, tipEn)
      else if ([zh, en].includes(node.title)) node.title = label(zh, en)
    }
    if (typeof view !== 'undefined') {
      const tab = $('analysisTab')
      replaceLabel(tab, '分析', 'Analysis')
      replaceLabel(tab, '实验条件', 'Conditions')
    }
    const notice = $('languagePreview')
    if (notice) notice.hidden = current !== preview
    // The remainder is Chinese, deliberately keep document lang=zh.
    // Updating the method heading must not regenerate the form or change draft
    // parameters, units, currentBasis, selected traces, or project state.
    if (typeof methods !== 'undefined') {
      const heading = $('caption')
      if (heading?.textContent && methods[tech]) heading.textContent = code(tech) + '　' + methodName(tech, methods[tech][0])
      const quick = $('methods')
      if (quick) for (const b of quick.querySelectorAll('[data-method-key]')) {
        const key = b.dataset.methodKey
        if (methods[key]) b.title = methodName(key, methods[key][0])
      }
    }
  }

  async function load() {
    try {
      const profile = await api('readUiLanguage')
      current = profile.language === preview ? preview : 'zh-CN'
      apply()
      if (profile.warning) status(profile.warning, true)
    } catch {
      // A missing/corrupt preference cannot stop offline experimentation.
      current = 'zh-CN'
      apply()
    }
  }

  async function settings() {
    const profile = await api('readUiLanguage')
    const choice = select([
      ['zh-CN', '简体中文（默认）'],
      [preview, 'English navigation preview · 部分英文'],
    ])
    choice.value = profile.language
    choice.setAttribute('aria-label', '界面导航语言 / Navigation language')
    const nodes = [
      el('p', '中文仍是完整界面。English navigation preview changes selected navigation labels and method names only.'),
      el('p', '仪器与安全提示、参数说明、分析结果、帮助与其他动态内容暂保留中文。Scientific data, axis units and sample names are never translated.'),
      line('界面导航语言 / Navigation language', choice),
    ]
    if (profile.warning) nodes.push(el('p', profile.warning))
    nodes.push(btn('保存 / Save', async () => {
      const saved = await api('setUiLanguage', { language: choice.value })
      current = saved.language
      apply()
      $('box').close()
      tools()
    }))
    nodes.push(btn('返回 / Back', tools))
    dialog('界面导航语言 / Navigation language', nodes)
  }
  // Keep the supported keys inspectable for coverage tests; no translation
  // functions are exposed to raw scientific data or record serialization.
  return { label, methodName, groupName, methodSearch, apply, load, settings }
})()
