'use strict'
const $ = (id) => document.getElementById(id)
function text(id, s) {
  const node = $(id)
  node.textContent = s
  if (id === 'plotName' || id === 'source') node.title = node.textContent
  return s
}
function el(tag, t) {
  const n = document.createElement(tag)
  n.textContent = t
  return n
}
function btn(t, fn) {
  const b = el('button', t)
  b.type = 'button'
  b.onclick = () => guard(fn)
  return b
}
function status(s, error = false) {
  text('status', s)
  $('status').classList.toggle('error', error)
}
function issue(e) {
  status(e.message, true)
  if ($('box').open) text('feedback', e.message)
}
async function guard(fn) {
  try {
    await fn()
  } catch (e) {
    issue(e)
  }
}
async function api(cmd, p = null) {
  const r = await window.pywebview.api.call(cmd, p)
  if (!r.ok) throw Error(r.error)
  return r.value
}
function bind(id, fn) {
  $(id).onclick = (e) => {
    e.preventDefault()
    guard(fn)
  }
}
function dialog(title, body) {
  text('title', title)
  text('feedback', '')
  $('body').replaceChildren(...body)
  if (!$('box').open) $('box').showModal()
}
function line(label, node) {
  const div = el('div', '')
  div.className = 'line'
  div.append(el('label', label), node)
  return div
}
function select(pairs) {
  const s = el('select', '')
  for (const [v, l] of pairs) s.add(new Option(l, v))
  return s
}
function signed(v) {
  return (v >= 0 ? '+' : '') + v.toFixed(4)
}
function time(s) {
  return s == null
    ? '—'
    : s >= 60
      ? Math.floor(s / 60) + ' min ' + (s % 60).toFixed(1) + ' s'
      : +s.toFixed(5) + ' s'
}
