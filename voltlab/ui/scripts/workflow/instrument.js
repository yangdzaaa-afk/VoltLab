'use strict'

// No port is opened until the operator picks an action for this run.
async function instrumentDialog() {
  if (playing || watching) throw Error('请先结束当前记录或目录监测')
  const pane = el('div', '')
  pane.id = 'benchPane'
  dialog('开路电位 · 空载检查', [pane])
  pane.append(el('p', '正在列出工作站端口…'))
  const info = await api('instrumentInfo')
  if (!pane.isConnected || !$('box').open) return
  const head = el('div', '')
  head.className = 'benchHead'
  head.append(el('strong', 'CHI660E'), el('span', '115200 baud　·　50 Hz'))
  const target = select(info.remote
    ? [['remote', '实验电脑 USB'], ['local', info.target]]
    : [['local', info.target]])
  target.id = 'benchTarget'
  const port = select([])
  port.id = 'benchPort'
  const dt = select(info.intervals.map((v) => [String(v), v >= 1 ? v + ' s' : Math.round(v * 1000) + ' ms']))
  dt.id = 'benchInterval'
  const plan = tech === 'ocp' ? fields() : {}
  const follow = info.intervals.includes(Number(plan.dt))
  dt.value = follow ? String(Number(plan.dt)) : '0.1'
  const duration = el('input', '')
  duration.type = 'number'
  duration.id = 'benchDuration'
  duration.min = '0'
  duration.max = '300'
  duration.step = 'any'
  duration.value = tech === 'ocp' ? plan.duration : '10'
  const hint = el('p', '')
  const summary = el('output', '')
  summary.id = 'benchPlan'
  const row = (label, control) => {
    const r = line(label, control)
    r.firstChild.htmlFor = control.id
    return r
  }
  const confirm = el('label', '')
  const isolated = el('input', '')
  isolated.id = 'benchIsolated'
  isolated.type = 'checkbox'
  confirm.className = 'benchVerify'
  confirm.append(isolated, el('span', '已核对端口，仪器空闲，电极夹已脱离电解池'))
  const feedback = el('output', '')
  feedback.id = 'benchValue'
  feedback.setAttribute('aria-live', 'polite')
  const one = btn('单次读数', () => begin(false))
  const start = btn('开始连续采集', () => begin(true))
  start.id = 'benchBegin'
  one.id = 'benchSpot'
  start.className = 'primary'
  const refresh = btn('重新检测', instrumentDialog)
  const footer = el('div', '')
  footer.className = 'benchActions'
  footer.append(refresh, one, start)
  const reference = $('kind').value === 'total'
    ? 'RHE 总偏移 ' + $('offset').value + ' V'
    : [$('kind').selectedOptions[0]?.textContent, 'pH ' + $('ph').value, $('temp').value + ' °C'].join(' · ')
  let count = 0
  let busy = false
  function validate() {
    const n = +duration.value / +dt.value
    count = Math.round(n)
    const valid = count >= 2 && count <= 3000 && +duration.value <= 300 && Math.abs(n - count) < 1e-6
    summary.textContent = valid
      ? 'OCPT　' + count.toLocaleString() + ' 点　·　原始读数逐点保存'
      : '请选择间隔的整数倍，2 至 3,000 点，最多 300 秒。'
    summary.classList.toggle('invalid', !valid)
    one.disabled = busy || !isolated.checked || !port.value
    start.disabled = one.disabled || !valid
    for (const c of [target, dt, duration, refresh]) c.disabled = busy
    port.disabled = busy || port.options.length < 2
    isolated.disabled = busy || !port.value
  }
  async function begin(series) {
    validate()
    if (series ? start.disabled : one.disabled) return
    text('feedback', '')
    busy = true
    validate()
    try {
      const common = { target: target.value, port: port.value, confirmed: isolated.checked }
      if (!series) {
        feedback.textContent = target.value === 'remote' ? '正在连接实验电脑并读取…' : '正在读取…'
        const r = await api('instrumentSpot', common)
        feedback.textContent = '空载输入　' + (r.potential_V * 1000).toFixed(3) + ' mV' +
          (r.near_limit ? '　接近量程上限' : '') + '　·　端口已关闭'
        return
      }
      const last = { files, view, ...payload() }
      const reply = await api('instrumentStart', {
        ...common, interval: +dt.value, points: count,
        options: { ref: ref(), area: $('area').value, paper: paper() },
      })
      await signalInput.present(reply, last, true)
    } catch (e) {
      feedback.textContent = ''
      throw e
    } finally {
      busy = false
      isolated.checked = false
      validate()
    }
  }
  target.onchange = () => {
    const remote = target.value === 'remote'
    const ports = remote ? (info.remote.available ? [info.remote.port] : []) : info.ports
    port.replaceChildren(new Option(ports.length ? '选择已核对的端口' : '未连接', ''))
    for (const name of ports) port.add(new Option(name, name))
    if (ports.length === 1) port.value = ports[0]
    hint.textContent = ports.length
      ? (remote ? '记录保存在本机。' : '') + '检查会切换测量通道。仅限固件 22.02，悬空读数不能作为样品电位。'
      : remote ? info.remote.issue : '未发现可用的 CP210x 端口。请检查工作站供电和 USB 连接，再点重新检测。'
    port.onchange()
  }
  port.onchange = () => {
    isolated.checked = false
    feedback.textContent = ''
    validate()
  }
  duration.oninput = dt.onchange = isolated.onchange = validate
  pane.replaceChildren(head, ...(info.remote ? [row('工作站连接', target)] : []), row('串口', port), row('采样间隔', dt), row('采集时长 / s', duration),
    summary, el('p', '显示换算　' + reference), hint, confirm, feedback, footer)
  if (tech === 'ocp' && !follow)
    summary.after(el('p', '原设置的间隔未经台架验证，当前选中 100 ms。'))
  target.onchange()
}
