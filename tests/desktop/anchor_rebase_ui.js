const assert = require('node:assert/strict')
const vm = require('node:vm')
const fs = require('node:fs')
const path = require('node:path')
const root = process.argv[2]
const nodes = new Map()
const $ = id => {
  if (!nodes.has(id)) nodes.set(id, { value: '', hidden: false, disabled: false })
  return nodes.get(id)
}
const oldLabels = ['Potential (V, raw ref)', 'Current (µA)']
const newLabels = ['Potential (V vs. RHE)', 'Current density (mA cm⁻²)']
const snapped = { text: 'peak', point: [1, 51], x: .5, y: 10, dx: .1, dy: .1, color: '#123456' }
const free = { text: 'free', x: .4, y: 1, dx: 0, dy: 0, color: '#123456' }
let response, pending
const state = {
  mode: 'window', basis: 'original', area: '', segment: '1',
  paper: { unit: 'µA' },
}
$('fromX').value = '0.4'
$('toX').value = '0.6'
$('relationship').value = 'curve'
const ctx = vm.createContext({
  $, view: 'curve', checked: () => [0], playing: false, revision: 1,
  text() {}, structuredClone, state, oldLabels, newLabels,
  async api(cmd, p) {
    assert.equal(cmd, 'rebaseAnchors')
    assert.deepEqual(Array.from(p.ids), [0])
    if (pending) await pending
    return structuredClone(response)
  },
})
for (const file of ['plots/annotations.js', 'shell/preview.js'])
  vm.runInContext(fs.readFileSync(path.join(root, 'voltlab/ui/scripts', file), 'utf8'), ctx)
const run = code => vm.runInContext(code, ctx)
run(`payload = () => ({
  ids: checked(),
  o: {
    ...state,
    fromX: $('fromX').value, toX: $('toX').value, relationship: $('relationship').value,
    paper: { ...state.paper, ...chartNotes.settings() },
  },
})`)
ctx.layer = { labels: oldLabels, items: [snapped, free] }
run('chartNotes.restore(layer); chartNotes.sync(); anchorReview.remember(payload())')
const oldScope = run('chartNotes.key()')
state.basis = 'raw'
state.area = '0.5'
state.paper = { unit: 'mA' }
run('chartNotes.sync()')
assert.equal(run('chartNotes.settings().annotations'), undefined)
response = {
  window: [.6, .8],
  annotations: { labels: newLabels, moved: [{ index: 0, mark: { ...snapped, x: .7, y: .02 } }] },
}
;(async () => {
  // A stale reply should neither edit the selected interval nor move a mark.
  let release
  pending = new Promise(resolve => { release = resolve })
  const stale = run('anchorReview.change(payload(), revision)')
  ctx.revision++
  release()
  const discarded = await stale
  assert.equal(discarded.transfer, undefined)
  assert.equal($('fromX').value, '0.4')
  pending = null

  // Even a current reply is only a proposal until the preview succeeds.
  const plan = await run('anchorReview.change(payload(), revision)')
  assert.equal(plan.p.o.fromX, '0.6')
  assert.equal(plan.p.o.toX, '0.8')
  assert.equal($('fromX').value, '0.4')
  assert.equal(plan.p.o.paper.annotations.items.length, 1)
  assert.equal(plan.p.o.paper.annotations.items[0].x, .7)
  plan.commitFields()
  plan.transfer.commit()
  ctx.updated = plan.p
  run('anchorReview.remember(updated)')
  assert.equal($('fromX').value, '0.6')
  assert.equal(run('chartNotes.settings().annotations.items[0].point[1]'), 51)
  const remaining = run('chartNotes.project()').find(([k]) => k === oldScope)[1]
  assert.equal(remaining.items.length, 1)
  assert.equal(remaining.items[0].text, 'free')

  // Switching back carries the same indexed mark, not a duplicate; the
  // original free coordinate remains local to its original scale.
  state.basis = 'original'
  state.area = ''
  state.paper = { unit: 'µA' }
  run('chartNotes.sync()')
  response = { window: [.4, .6], annotations: { labels: oldLabels, moved: [{ index: 0, mark: snapped }] } }
  const back = await run('anchorReview.change(payload(), revision)')
  back.commitFields()
  back.transfer.commit()
  assert.equal($('fromX').value, '0.4')
  const marks = run('chartNotes.settings().annotations.items')
  assert.equal(marks.length, 2)
  assert.equal(marks.filter(m => m.point).length, 1)
  assert.equal(marks.find(m => m.point).x, .5)
})().catch(e => { console.error(e); process.exitCode = 1 })
