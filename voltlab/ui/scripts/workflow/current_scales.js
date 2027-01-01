'use strict'

// These monitors always use measured current, before density conversion or
// analysis. Only the central publication plot participates in figure export.
function showCurrentScales(view, issue) {
  const root = $('currentScales')
  if (!root) return
  const t = streamLabel
  if (!view || !view.x.length) {
    root.hidden = !issue
    root.replaceChildren()
    if (issue) root.textContent = t('多标度电流图暂不可用', 'Current monitors unavailable')
    return
  }
  const [low, high] = view.limits
  const coord = x => 320 * (x - low) / (high - low)
  const number = x => String(Number(x.toPrecision(5))).replace(/^-/, '−')
  const unit = max => {
    const [factor, label] = [[1, 'A'], [1e3, 'mA'], [1e6, 'µA'], [1e9, 'nA'], [1e12, 'pA']]
      .find(([n]) => n * max >= 0.999999) || [1e12, 'pA']
    return number(factor * max) + ' ' + label
  }
  const svg = (tag, attrs) => {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag)
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value)
    return node
  }
  const label = view.method === 'DPA' && view.channel === 0 ? 'ΔI'
    : ['DPA','DDPA'].includes(view.method) ? 'I' + (view.channel + (view.method === 'DPA' ? 0 : 1)) : 'I'
  const panels = view.fractions.map(fraction => {
    const max = view.fullScale * fraction
    const ordinate = y => 40 * (1 - y / max)
    const box = el('div')
    const title = el('div')
    title.className = 'scaleHeading'
    const clipped = view.y.some(value => Math.abs(value) > max)
    title.append(el('strong', label + '  ±' + unit(max)), el('span', number(100 * fraction) + '%'))
    if (clipped) {
      const warning = el('span', t('超出图幅', 'Clipped'))
      warning.className = 'scaleClip'
      title.append(warning)
    }
    const plot = svg('svg', { viewBox: '0 0 320 80', preserveAspectRatio: 'none', role: 'img',
      'aria-label': title.textContent + t(' · 原始电流', ' · Raw current') })
    // Let the viewport clip the path. Clamping Y would create false plateaus.
    let path = ''
    for (let j = 0; j < view.x.length; ++j)
      path += (j ? 'L' : 'M') + coord(view.x[j]).toFixed(2) + ' ' + ordinate(view.y[j]).toFixed(2)
    plot.append(svg('path', { d: 'M0 40H320', stroke: '#b7c2cd', 'stroke-width': 1 }),
      svg('path', { d: path, stroke: '#0072b2', 'stroke-width': 1.45, fill: 'none' }))
    const x = coord(view.last[0])
    const y = ordinate(view.last[1])
    plot.append(svg('circle', {cx: x, cy: y, r: 3, fill: '#0072b2'}))
    const axis = el('div')
    axis.className = 'scaleAxis'
    axis.append(el('span', number(low)), el('span', view.axis === 'E' ? 'E (V vs. Ref)' : 'Time (s)'), el('span', number(high)))
    box.title = t('主图下方仅监视原始电流，超出图幅的读数仍保留。', 'These monitors show raw current. Values outside each view are retained.')
    box.append(title, plot, axis)
    return box
  })
  root.replaceChildren(...panels)
  root.hidden = false
}
