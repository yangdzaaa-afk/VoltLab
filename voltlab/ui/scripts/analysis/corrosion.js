const corrosion = (() => {
  const fields = $('options').elements
  const control = (name) => fields.namedItem(name)
  const round = (v) => Number(v.toFixed(7))
  const current = (x) => {
    const [value, unit] = [
      [1, 'A'],
      [1e3, 'mA'],
      [1e6, 'µA'],
      [1e9, 'nA'],
      [1e12, 'pA'],
    ].find(([f]) => x * f >= 1 || f === 1e12)
    return +(x * value).toPrecision(5) + ' ' + unit
  }
  function show() {
    $('corrMaterial').hidden = control('corrRates').value !== 'yes'
    control('corrEq').placeholder = control('corrStyle').value === 'fit' ? 'Fit 重新找零点' : '自动找零点'
  }
  function clear() {
    for (const k of ['corrEq', 'corrALow', 'corrAHigh', 'corrCLow', 'corrCHigh']) control(k).value = ''
  }
  $('corrReset').onclick = () => {
    clear()
    schedule(0)
  }
  for (const name of ['corrStyle', 'corrRates', 'corrSegment']) {
    control(name).addEventListener('input', () => {
      if (name === 'corrSegment') clear()
      if (name === 'corrStyle' && control(name).value === 'fit') control('corrEq').value = ''
      show()
    })
  }
  function pick(values, range) {
    if (!values?.length) return
    const eq = values[0].eq + values[0].shift
    const key = range[0] >= eq ? 'corrA' : range[1] <= eq ? 'corrC' : null
    if (!key || range[1] - range[0] < 0.01) {
      text('readout', '请在平衡电位一侧拖选，宽度至少 10 mV')
      return
    }
    $('corrWindows').open = true
    control(key + 'Low').value = range[0]
    control(key + 'High').value = range[1]
    schedule(0)
  }
  function render(values, names, colors) {
    const d = values[0]
    text('plotName', '腐蚀分析　' + d.segment + ' / ' + d.segments + ' 段')
    text('resultTitle', '腐蚀分析结果')
    show()
    const fmt = (x) => Number(x.toPrecision(5))
    const resistance = (v) =>
      v >= 1e6 ? fmt(v / 1e6) + ' MΩ' : v >= 1e3 ? fmt(v / 1e3) + ' kΩ' : fmt(v) + ' Ω'
    const head = $('readout')
    head.replaceChildren(
      el('span', 'Eeq'),
      el('b', fmt(d.eq + d.shift) + ' V'),
      el('span', 'Icorr'),
      el('b', current(d.icorr)),
    )
    if (d.rp) head.append(el('span', 'Rp'), el('b', resistance(d.rp)))
    if (d.flags.length) head.append(el('span', '请复核区间'))
    values.forEach((v, i) => {
      const a = el('article', '')
      a.style.setProperty('--series', colors[i])
      a.className = 'corrosionResult'
      const put = (name, val) => {
        const x = el('div', '')
        x.append(el('small', name), el('strong', val))
        a.append(x)
      }
      a.append(el('b', names[i]))
      if (v.flags.length) {
        const message = el('p', v.flags.join('。') + '。')
        message.className = 'corrWarn'
        a.append(message)
      }
      put('Eeq · RHE', fmt(v.eq + v.shift) + ' V')
      put('Icorr', current(v.icorr))
      if (v.jcorr) put('jcorr', current(v.jcorr) + '/cm²')
      if (v.rp) put('Rp', resistance(v.rp))
      if (v.gram != null) {
        put('年腐蚀深度', fmt(v.mm) + ' mm/y')
        put('年腐蚀深度', fmt(v.mil) + ' mil/y')
        put('减薄速度', fmt(v.ang) + ' Å/min')
        put('失重速率', fmt(v.gram) + ' g/h')
      }
      for (const [key, title] of [
        ['c', '阴极'],
        ['a', '阳极'],
      ]) {
        const q = v[key]
        if (!q) continue
        const item = el('div', '')
        item.className = 'peakHead'
        item.append(el('small', title + '  ·  ' + q.n + ' 点'), el('small', 'R² ' + q.r2.toFixed(4)))
        a.append(item)
        const bounds = q.actual.map((x) => round(x + v.shift)).sort((a, b) => a - b)
        put('区间 / V', bounds.map((x) => x.toFixed(4)).join(' – '))
        put('β', fmt(q.beta * 1000) + ' mV/dec')
        put('带符号斜率', fmt(q.m) + ' dec/V')
        put('平衡点外推', fmt(q.intercept))
      }
      if (v.intersect) {
        put('两线交点', fmt(v.cross + v.shift) + ' V')
        put('交点电流', current(v.intersect))
      }
      if (v.linear) put('Rp 窗口 · ' + v.linear.n + ' 点', 'R² ' + v.linear.r2.toFixed(4))
      const copy = btn('沿用这组拟合范围', () => {
        for (const [key, k] of [
          ['corrC', 'c'],
          ['corrA', 'a'],
        ]) {
          control(key + 'Low').value = v[k] ? round(v[k + 'l'] + v.shift) : ''
          control(key + 'High').value = v[k] ? round(v[k + 'h'] + v.shift) : ''
        }
        $('corrWindows').open = true
        schedule(0)
      })
      copy.type = 'button'
      a.append(copy)
      $('notes').append(a)
    })
  }
  return { pick, render, show }
})()
