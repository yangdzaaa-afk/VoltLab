'use strict'
const assert = require('node:assert/strict')
const fs = require('node:fs')
const vm = require('node:vm')
const path = require('node:path')
const {start, info} = JSON.parse(fs.readFileSync(0, 'utf8'))
const root = process.argv[2]
const nodes = new Map()
const node = id => {
  if (!nodes.has(id)) nodes.set(id, {
    textContent: '', value: '', children: [],
    replaceChildren(...children) { this.options = children },
    add(row, index) { this.options.splice(index, 0, row) },
    close() {}, scrollIntoView() {}, querySelector() { return {textContent: ''} },
    classList: {toggle() {}},
  })
  return nodes.get(id)
}
node('files').children = start.files.map((_, i) => node('file' + i))
let english = false, starts = 0, presentations = 0
const ctx = vm.createContext({
  document: {getElementById: node},
  Option: function(label, value) { this.textContent = label; this.value = String(value) },
  uiLanguage: {label: (zh, en) => english ? en : zh},
  reply: start, info, files: start.files, paused: false, livePending: false, liveIssue: '',
  presentRecord() { presentations++ }, startPlayback() { starts++ },
  channelLine: row => row[0],
  desk: {decorate() {}}, watching: false,
})
for (const file of ['shell/controls.js', 'workflow/instrument.js', 'workflow/monitor.js', 'workflow/stream.js']) {
  vm.runInContext(fs.readFileSync(path.join(root, file), 'utf8'), ctx)
}
const evaluate = code => vm.runInContext(code, ctx)
;(async () => {
  await evaluate('signalInput.present(reply, {}, false)')
  evaluate('signalInput.progress(info)')
  assert.match(node('source').textContent, /等待写入/)
  assert.match(node('live').textContent, /I原始 .*Q接收累计 .* C.*已存 28/)
  const before = JSON.stringify([ctx.files, info, node('liveChannel').value, node('snapshot').disabled])
  english = true
  evaluate('refreshLiveLanguage()')
  assert.match(node('source').textContent, /Waiting for writes.*28 points/)
  assert.match(node('live').textContent, /I raw .*Q receiver cumulative .* C.*Saved 28/)
  assert.match(node('live').title, /not independent firmware coulomb count/)
  assert.equal(node('watch').textContent, 'Monitor BIN folder')
  assert.equal(JSON.stringify([ctx.files, info, node('liveChannel').value, node('snapshot').disabled]), before)
  assert.equal(starts, 1)
  assert.equal(presentations, 1)
  assert.equal(evaluate("liveMeasurementText({potential:{value:0.6,source:'原始电位，未换算 RHE'}}).text"), 'E raw 0.6 V')
  assert.match(evaluate("benchPortIssue({ports:[],blockedPorts:['COM7']},{value:'local'},{value:'COM7'})"), /previous exit is unconfirmed/)
  const raw = '异常 COM7：退出未确认，请保持断开并现场核实仪器状态'
  ctx.raw = raw
  assert.match(evaluate('runtimeNotice(raw)'), /Exit unconfirmed: keep clips disconnected/)
  assert.ok(evaluate('runtimeNotice(raw)').endsWith(raw))
  assert.equal(evaluate("runtimeNotice('样品原始.csv')"), '样品原始.csv')
  assert.match(evaluate("terminalMeasurementText({state:'complete'}).text"), /Integrity requires review/)
  assert.equal(evaluate("terminalMeasurementText({state:'complete'}).review"), true)
  english = false
  evaluate('refreshLiveLanguage()')
  assert.match(node('live').textContent, /I原始 .*Q接收累计 .* C.*已存 28/)
  assert.equal(evaluate('runtimeNotice(raw)'), raw)
  const trigger = node('operatorStop')
  assert.equal(trigger.hidden, true) // Streaming BIN cannot change instrument stop rules.
  const panels = [], calls = []
  const element = () => ({
    style: {}, children: [], offsetWidth: 340,
    setAttribute(k, value) { this[k] = value },
    add(option) { this.children.push(option) },
    append(...args) { this.children.push(...args) },
    focus() {}, remove() { this.closed = true },
  })
  ctx.document.createElement = element
  ctx.document.body = {append(panel) { panels.push(panel) }}
  trigger.setAttribute = element().setAttribute
  trigger.getBoundingClientRect = () => ({left: 50, top: 602})
  ctx.window = {
    innerWidth: 960, innerHeight: 720,
    pywebview: {api: {call: async (cmd, p) => {
      calls.push({cmd, ...p})
      if (cmd === 'manualPause') {
        return {ok: true, value: {revision: p.revision+1, phase: 'pausePending', action: null}}
      }
      const latest = {mode: p.mode, value: p.value, after: 28}
      return {ok: true, value: {editable: true, revision: p.revision + 1, latest}}
    }}},
  }
  ctx.reply.options.capture = {origin: 'sample-transport-replay', method: 'i-t'}
  await evaluate('signalInput.present(reply, {}, true)')
  info.capture.operatorStop = {editable: false, revision: 0, latest: null}
  evaluate('signalInput.progress(info)')
  assert.equal(trigger.disabled, true)
  info.capture.operatorStop.editable = true
  evaluate('signalInput.progress(info)')
  assert.equal(trigger.hidden, false)
  assert.equal(trigger.disabled, false)
  trigger.onclick()
  let panel = panels.at(-1)
  const [mode, value, unit] = panel.children[1].children
  assert.equal(unit.textContent, 'C')
  mode.value = 'below'
  mode.onchange()
  assert.equal(unit.textContent, 'mA')
  await panel.children.at(-1).children.at(-1).onclick()
  assert.equal(calls.length, 0)
  value.value = '0.005'
  await panel.children.at(-1).children.at(-1).onclick()
  assert.deepEqual(calls[0], {cmd: 'operatorStop', record: start.record, revision: 0, mode: 'below', value: 5e-6})
  assert.equal(panel.closed, true)
  // A late poll must not overwrite the newer edit or resubmit a stale revision.
  evaluate('signalInput.progress(info)')
  assert.match(trigger.textContent, /≤ 0.005 mA/)
  trigger.onclick()
  panel = panels.at(-1)
  await panel.children.at(-1).children[0].onclick()
  assert.deepEqual(calls[1], {cmd: 'operatorStop', record: start.record, revision: 1, mode: 'off', value: null})
  assert.equal(panel.closed, true)
  assert.equal(trigger.textContent, '运行截止…')
  trigger.onclick()
  info.capture.operatorStop.editable = false
  evaluate('signalInput.progress(info)')
  assert.equal(panels.at(-1).closed, true)
  assert.equal(trigger.disabled, true)
  const reverse = node('manualReverse')
  assert.equal(reverse.hidden, true)
  delete info.capture.operatorStop
  info.capture.manualReverse = {editable: true, revision: 0, segment: 1, segments: 3}
  evaluate('signalInput.progress(info)')
  assert.equal(reverse.hidden, false)
  assert.equal(reverse.textContent, '反扫')
  await Promise.all([reverse.onclick(), reverse.onclick()])
  assert.deepEqual(calls.slice(2), [{cmd: 'manualReverse', record: start.record, revision: 0, segment: 1}])
  info.capture.manualReverse = {editable: false, revision: 1, segment: 1, segments: 3, state: 'draining'}
  evaluate('signalInput.progress(info)')
  assert.equal(reverse.disabled, true)
  assert.match(reverse.textContent, /反扫已发/)
  english = true
  info.capture.manualReverse = {editable: true, revision: 1, segment: 3, segments: 3, state: 'inferred'}
  evaluate('signalInput.progress(info)')
  assert.equal(reverse.textContent, 'End final leg')
  delete info.capture.manualReverse
  evaluate('signalInput.progress(info)')
  assert.equal(reverse.hidden, true)
  const pause = node('manualPause')
  assert.equal(pause.hidden, true)
  info.capture.manualPause = {revision: 0, phase: 'running', action: null, cutoff: true}
  evaluate('signalInput.progress(info)')
  assert.equal(pause.disabled, true)
  assert.match(pause.title, /uninterrupted/)
  assert.equal(pause.textContent, 'Cutoff active')
  info.capture.manualPause = {revision: 0, phase: 'running', action: 'pause'}
  evaluate('signalInput.progress(info)')
  assert.equal(pause.textContent, 'Pause acquisition')
  await Promise.all([pause.onclick(), pause.onclick()])
  assert.deepEqual(calls.slice(3), [{cmd: 'manualPause',record: start.record,revision: 0,action: 'pause'}])
  evaluate('signalInput.progress(info)')
  assert.equal(pause.disabled, true)
  english = false
  info.capture.manualPause = {revision: 2,phase:'held',held:true,action:'resume'}
  evaluate('signalInput.progress(info)')
  assert.equal(pause.textContent, '恢复采集')
  assert.match(node('live').textContent, /电极仍可能带电/)
  assert.match(node('live').title, /无读数/)
  delete info.capture.manualPause
  evaluate('signalInput.progress(info)')
  assert.equal(pause.hidden, true)
})().catch(e => { console.error(e); process.exitCode = 1 })
