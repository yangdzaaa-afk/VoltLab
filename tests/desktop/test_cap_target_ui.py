"""Execute the actual target button handler with a minimal browser-state double."""

import shutil
import subprocess
from pathlib import Path

import pytest

NODE = shutil.which("node")


@pytest.mark.skipif(not NODE, reason="Node.js not installed")
def test_target_confirm_cancel_and_stale_selection():
    source = Path(__file__).resolve().parents[2] / "voltlab/ui/scripts/analysis/graphs.js"
    js = r"""
const assert = require('node:assert/strict')
const vm = require('node:vm'), fs = require('node:fs')
let button, accepted = false, calls = 0, messages = [], pending = null
let selection = [0, 1, 2], inputs = 0
const target = {
  value: '0.72',
  closest: selector => {
    assert.equal(selector, '.cap')
    return {after: n => {button = n}}
  },
  dispatchEvent: event => {
    assert.equal(event.type, 'input')
    assert.equal(event.bubbles, true)
    inputs++
  }
}
const dummy = {addEventListener() {}}
const ctx = {
  $: id => id === 'options' ? {elements: {target}} : dummy,
  el: (tag, textContent) => ({tag, textContent}),
  guard: fn => fn(),
  api: async (command, p) => {
    assert.equal(command, 'capTarget')
    assert.deepEqual(p.ids, selection)
    calls++
    if (pending) await pending
    return {axis: 'Potential (V vs. RHE)', low: 0.8, high: 1.1, target: 0.95, count: 3}
  },
  payload: () => ({ids: [...selection], o: {mode: 'cap', target: target.value}}),
  confirm: msg => {messages.push(msg); return accepted},
  playing: false,
  Event: class {constructor(type, init) {this.type = type; this.bubbles = init.bubbles}}
}
vm.createContext(ctx)
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), ctx)
;(async () => {
  assert.equal(button.type, 'button')
  assert.equal(button.className, 'cap')
  assert(button.hidden)
  await button.onclick()
  assert.equal(calls, 1)
  assert.equal(target.value, '0.72')
  assert.equal(inputs, 0)
  assert.match(messages[0], /V vs RHE/)
  assert.match(messages[0], /不代表无 Faradaic/)
  accepted = true
  await button.onclick()
  assert.equal(target.value, '0.95')
  assert.equal(inputs, 1)
  // Async response after changing selection may never overwrite target.
  let release
  pending = new Promise(resolve => {release = resolve})
  const stale = button.onclick()
  selection = [3, 4, 5]
  release()
  await assert.rejects(stale, /更新/)
  assert.equal(inputs, 1)
  assert.equal(messages.length, 2)
  ctx.playing = true
  await assert.rejects(button.onclick(), /已完成/)
  assert.equal(calls, 3)
})().catch(error => {console.error(error); process.exitCode = 1})
"""
    subprocess.run([NODE, "-e", js, str(source)], check=True, capture_output=True, text=True)
