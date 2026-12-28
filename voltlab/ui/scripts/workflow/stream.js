'use strict'

// Channel previews exist only while reading. Python publishes the complete library
// once the last transaction finishes, including any unselected channels.
const signalInput = (() => {
  let active = null

  const sources = [
    ['swv', '方波伏安　SWV'],
    ['whole', '计时电流　i-t'],
    ['truncated', '计时电流　中途断开'],
    ['imp', '交流阻抗　IMP'],
    ['file', '从 VLRX 文件读取…'],
  ]
  const descriptions = {
    swv: '用合成信号观察正向、反向电流及其差值。切换显示通道不会少存数据。',
    whole: '合成信号的第 351 点带有溢出标志，可在原始数据表中检查。',
    truncated: '合成信号在第 751 点中断。程序只保留此前完整的采样点。',
    imp: '合成阻抗谱采用 12 Ω 串联 180 Ω 与 80 µF 的并联支路。',
    file: '跟随写入时，程序等到当前块完整并通过校验后才更新曲线。可随时手动结束。',
  }

  function open() {
    if (watching) throw Error('请先停止目录监测')
    if (playing) throw Error('请先结束当前记录')
    const pane = el('div', '')
    pane.id = 'inputPane'
    const source = select(sources)
    const summary = el('div', '')
    summary.className = 'streamSummary'
    const name = el('strong', '')
    const meta = el('span', '')
    summary.append(name, meta)
    const choose = btn('另选文件…', () => inspect('file'))
    const channel = el('select', '')
    const speed = select([
      ['6', '约 6 秒'],
      ['15', '约 15 秒'],
      ['30', '约 30 秒'],
      ['0', '尽快读完'],
      ['follow', '跟随文件写入'],
    ])
    speed.value = '15'
    const idle = select([
      ['0', '等到手动结束'],
      ['5', '5 秒无完整新点'],
      ['30', '30 秒无完整新点'],
      ['120', '2 分钟无完整新点'],
      ['600', '10 分钟无完整新点'],
      ['3600', '1 小时无完整新点'],
    ])
    const deadline = field('停止跟随', 'inputIdle', idle)
    deadline.hidden = true
    speed.onchange = () => {
      deadline.hidden = speed.value !== 'follow'
    }
    const mode = select([
      ['raw', '曲线与极值'],
      ['autopeak', '自动寻峰'],
    ])
    const note = el('p', '')
    const reference = el('p', '')
    reference.className = 'streamReference'
    const start = btn('开始离线接收', begin)
    start.className = 'primary'
    start.id = 'inputBegin'
    let input = null
    let previous = ''
    function field(title, id, element) {
      element.id = id
      const row = line(title, element)
      row.firstChild.htmlFor = id
      return row
    }
    function update() {
      if (!input) return
      const row = input.channels[+channel.value]
      mode.options[1].disabled = !row.peaks
      mode.value = row.peaks ? 'autopeak' : 'raw'
      mode.disabled = !row.peaks
      const kind = $('kind')
      const electrode = kind.selectedOptions[0]?.textContent
      reference.hidden = !['E', 'V', 'ZE'].includes(row.kind)
      reference.textContent =
        kind.value === 'total'
          ? '按主界面总偏移 ' + $('offset').value + ' V 换算至 RHE'
          : [electrode, 'pH ' + $('ph').value, $('temp').value + ' °C', '换算至 RHE'].join('　')
    }
    function busy(on) {
      source.disabled = choose.disabled = on
      start.disabled = on || !input
    }
    async function inspect(key) {
      busy(true)
      text('feedback', '')
      try {
        const descriptor = await api('captureInspect', { source: key })
        if (!descriptor) return
        input = descriptor
        previous = key
        name.textContent = input.title
        meta.textContent = [
          input.origin === 'synthetic' ? '合成自检' : '外部字节 · 未验证',
          input.planned.toLocaleString() + ' 点',
          input.channels.length + ' 路全部保存',
        ].join('　')
        choose.hidden = !input.file
        note.textContent = descriptions[key]
        channel.replaceChildren()
        input.channels.forEach(({ label, kind }, i) => {
          const title = [label, types[kind] || kind].filter(Boolean).join(' · ')
          channel.add(new Option(title, i))
        })
        channel.disabled = channel.length === 1
        speed.options[4].disabled = !input.file
        if (speed.value === 'follow' && !input.file) speed.value = '15'
        speed.onchange()
        update()
      } finally {
        source.value = previous
        busy(false)
      }
    }
    async function begin() {
      if (!input || active) return
      busy(true)
      const last = { files, view, ...payload() }
      try {
        const follow = speed.value === 'follow'
        const options = {
          ...Object.fromEntries(new FormData($('options'))),
          ref: ref(),
          area: $('area').value,
          paper: paper(),
        }
        const reply = await api('captureStart', {
          token: input.token,
          channel: +channel.value,
          mode: mode.value,
          follow,
          idle: follow ? +idle.value : 0,
          seconds: follow ? 0 : +speed.value,
          options,
        })
        active = { last, offset: reply.offset }
        $('box').close()
        try {
          presentRecord(reply.files, reply.ids, reply.options)
          startPlayback(reply.record)
          text(
            'shift',
            reply.options.shift == null
              ? '当前数据不换算电位'
              : 'RHE = E参比 ' + signed(+reply.options.shift) + ' V',
          )
          $('files').children[reply.ids[0]]?.scrollIntoView({ block: 'nearest' })
        } catch (e) {
          const stopped = await api('end')
          finish(stopped)
          throw e
        }
      } finally {
        busy(false)
      }
    }
    source.onchange = () => guard(() => inspect(source.value))
    channel.onchange = update
    const actions = el('div', '')
    actions.className = 'streamActions'
    actions.append(el('span', '只读测试数据，不连接仪器'), start)
    pane.append(
      field('输入来源', 'inputSource', source),
      summary,
      choose,
      field('显示通道', 'inputChannel', channel),
      field('同步分析', 'inputMode', mode),
      field('读取速度', 'inputSpeed', speed),
      deadline,
      reference,
      note,
      actions,
    )
    dialog('离线分块接收', [pane])
    return inspect('swv')
  }

  function progress(info) {
    const s = info.capture
    const count = info.points.toLocaleString()
    const action = paused ? '读取暂停' : s.waiting ? '等待写入' : '离线接收'
    text('source', action + ' · ' + s.method + ' · ' + count + ' 点')
    text(
      'live',
      [
        '已存 ' + count + ' / ' + info.total.toLocaleString() + ' 点',
        s.channels + ' 路',
        s.waiting && s.pendingBytes ? '下个点 ' + s.pendingBytes + '/' + s.sampleBytes + ' 字节' : '',
        s.waiting && s.remaining != null && !paused ? '等待上限还剩 ' + s.remaining + ' 秒' : '',
        s.overflows ? '溢出 ' + s.overflows + ' 点' : '',
        info.saved ? info.saved + ' 次变更或标记' : '',
      ]
        .filter(Boolean)
        .join(' · '),
    )
    $('live').title = s.waiting || '已校验 ' + s.blocks + ' 个输入块'
    $('snapshot').disabled = !info.points || livePending || !!liveIssue
    for (let i = active.offset; i < files.length; ++i) {
      files[i][2] = info.points
      const line = $('files').children[i].querySelector('small')
      line.textContent = (files[i][4] || types[files[i][1]]) + '　' + count + ' 点'
    }
  }

  function finish(info) {
    if (!active) return
    const { last, offset } = active
    active = null
    freeze(false)
    const library = info?.library
    const data = library?.ids.length
    if (data) {
      presentRecord(library.files, library.ids, library.options)
      $('files').children[library.ids[0]]?.scrollIntoView({ block: 'nearest' })
    } else {
      for (let i = offset; i < files.length; ++i) recipes.delete(String(i))
      presentRecord(last.files, last.ids, last.o)
      if (last.view !== 'curve') switchView(last.view)
    }
    const problem = info?.error || info?.capture?.issue
    const count = info?.points?.toLocaleString() || '0'
    const summary = data
      ? (info.state === 'complete' ? '已收齐' : '保留片段') +
        ' · ' +
        count +
        ' 点 × ' +
        info.capture.channels +
        ' 路'
      : '未生成记录'
    const overflow = info?.capture?.overflows
    const warning = overflow ? ' · 溢出 ' + overflow + ' 点' : ''
    text('live', info?.error ? '写入异常 · 请核对历史记录' : summary + warning)
    $('live').title = problem || '离线接收记录已保存到历史'
    status(problem || '各通道已保存，可在历史记录中查看标记和分析条件', !!problem)
  }

  return {
    open,
    progress,
    finish,
    get active() {
      return !!active
    },
  }
})()
