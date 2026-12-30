'use strict'

// Project state contains no paths to reopen, device actions, timers or executable macros.
// Raw arrays stay in Python. Only the stable positions in the library cross the bridge.
const projectState = (() => {
  const formData = (id) => Object.fromEntries(new FormData($(id)))
  function style(which) {
    if (view === which) return formData('styleForm')
    return Object.fromEntries(
      Object.entries(styles[which] || {})
        .filter(([key]) => key !== 'annotations')
        .map(([k, v]) => [k, String(v)]),
    )
  }
  function snapshot() {
    return {
      fileCount: files.length,
      selection: checked(),
      view,
      detail: planDetails,
      draft: { ...row(), name: $('name').value, automaticName: isAutomaticPlanName() },
      drafts: [...drafts],
      queue,
      edit,
      linked,
      filter: $('filter').value,
      limit: +$('limit').value,
      options: formData('options'),
      analysisConditions: conditionScope.save(),
      styles: { wave: style('wave'), curve: style('curve') },
      models: {
        cvmodel: cvSim.get() ?? null,
        circuit: circuits.get() ?? null,
        quant: quant.get() ?? null,
      },
      recipes: [...recipes].filter(
        ([key, r]) => key && (r.steps.length || r.undo.length || r.redo.length),
      ),
      manual: hand.project(),
      annotations: chartNotes.project(),
    }
  }
  function restore(initial) {
    // Called once in a fresh window. Never merge indices with another document.
    const { state: s, files: list, summary } = initial
    table(s.queue, summary)
    edit = s.edit
    text('enqueue', edit < 0 ? planLabel('加入实验序列', 'Add to sequence') : planLabel('保存修改', 'Save changes'))
    for (const [k, r] of s.drafts) drafts.set(k, r)
    planDetails = s.detail
    const draft = s.draft
    macroOrigin = draft.macro || null
    legacyFields = draft.legacyFields || null
    applySettings(draft, 'wave')
    method(draft.tech, draft.fields, draft.currentBasis)
    setPlanName(draft.name, draft.automaticName === true)
    setBasis(draft.basis)
    if (s.models.quant) quant.restore(s.models.quant)
    if (s.models.circuit) circuits.restore(s.models.circuit)
    if (s.models.cvmodel) cvSim.restore(s.models.cvmodel)
    for (const [key, r] of s.recipes) recipes.set(key, r)
    chartNotes.loadProject(s.annotations)
    hand.loadProject(s.manual)
    associate(s.linked, s.selection)
    $('options').reset()
    formSet($('options'), s.options)
    $('styleForm').reset()
    formSet($('styleForm'), s.styles.wave)
    styles.curve = s.styles.curve
    conditionScope.restore(s.analysisConditions || [])
    if (list.length || s.view === 'curve') {
      // Legacy projects used one shared strip; retain its explicitly saved value
      // only for the saved selection, never for other imported traces.
      const saved = s.analysisConditions ? null : { ...s.draft, basis: s.options.basis }
      drawFiles(list, s.selection, [], true, saved)
      $('limit').value = s.limit
      text('pct', s.limit + '%')
      $('filter').value = s.filter
      $('filter').oninput()
    }
    if (s.view === 'wave') switchView('wave')
    else schedule(0)
    text('live', '项目 · ' + initial.name)
  }

  return { snapshot, restore }
})()
