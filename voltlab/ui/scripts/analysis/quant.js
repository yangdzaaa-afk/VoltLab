'use strict'
const quant = (() => {
  const clone = (o) => JSON.parse(JSON.stringify(o))
  const fmt = (x, k = 6) => (x == null ? '—' : Number(x.toPrecision(k)).toString())
  const column = (key, label, width) => ({ key, label, width })
  const quantityUnits = { current: '峰电流 / 区间均值', charge: '电量', area: '峰面积' }
  const units = { A: 'A', mA: 'mA', µA: 'µA', nA: 'nA' }
  const shape = { gaussian: '高斯峰', diffusion: '扩散峰', sigmoid: 'S 形波' }
  const role = { standard: '标准', sample: '未知', skip: '忽略' }
  const signals = { raw: '原曲线', semi: '半微分', derivative: '一阶导数' }
  const rules = {
    linear: '普通线性回归',
    chi21: 'CHI 21.02',
    weighted: '自定权重',
    origin: '过原点',
    none: '点线图',
  }
  const size = 60,
    values = { external: '外标', addition: '标准加入', volume: '体积校正', xy: 'XY' }
  const initial = () => ({ name: '', role: 'standard', x: '', y: '', weight: 1, dilution: 1 })
  const species = () => ({ name: '', low: '', high: '', slope: '', intercept: 0 })
  const isReport = () => ['report', 'time'].includes(q.method)
  const isAdd = () => ['addition', 'volume'].includes(q.method)
  const sheets = {}
  let currentKey = 'external',
    q,
    source,
    page = 0,
    cached,
    applied,
    rev = 0,
    timer
  function defaultSheet(method) {
    const report = ['report', 'time'].includes(method)
    const d = {
      method,
      title: '',
      note: '',
      xunit: method === 'xy' ? '' : 'µM',
      yunit: method === 'xy' ? '' : 'µA',
      xlabel: '',
      ylabel: '',
    }
    if (report)
      return {
        ...d,
        species: [species()],
        quantity: 'height',
        shape: 'diffusion',
        signal: 'raw',
        unit: 'µA',
        policy: 'first',
        ordinal: 1,
        segment: 0,
        scale: 'rhe',
        absolute: method === 'report',
        width: 0.5,
        polarity: 'scan',
      }
    const rows = Array.from({ length: 6 }, initial)
    if (method === 'addition' || method === 'volume') {
      rows[0].name = '未加标'
      rows[0].x = 0
    }
    if (method === 'external') rows.at(-1).role = 'sample'
    return {
      ...d,
      rows,
      rule: method === 'xy' ? 'none' : method === 'volume' ? 'linear' : 'chi21',
      stock: '',
      initial: '',
      absolute: true,
      unit: 'µA',
      field: 'current',
    }
  }
  function notice(s, error = false) {
    text('qStatus', s)
    $('qStatus').classList.toggle('error', error)
  }
  function wrap(fn) {
    return async (...args) => {
      try {
        await fn(...args)
      } catch (e) {
        notice(e.message, true)
      }
    }
  }
  function button(title, fn, id = '') {
    const b = el('button', title)
    b.type = 'button'
    b.onclick = wrap(fn)
    if (id) b.id = id
    return b
  }
  function setMethod(key, data) {
    currentKey = key
    if (!sheets[key] || data) sheets[key] = { ...defaultSheet(key), ...clone(data || {}) }
    q = sheets[key]
    page = 0
    $('qMethod').value = key
    $('qLabels').open = false
    setup()
    table()
    schedule()
  }
  function control(key, title, options = null, parent = 'qSettings', rebuild = false) {
    const l = el('label', ''),
      n = options && options !== true ? select(Object.entries(options)) : el('input', '')
    n.id = 'q_' + key
    if (options === true) {
      n.type = 'checkbox'
      n.checked = !!q[key]
    } else n.value = q[key] ?? ''
    n.oninput = () => {
      q[key] = options === true ? n.checked : n.value
      if (rebuild) {
        setup()
        table()
      }
      schedule()
    }
    l.append(el('span', title), n)
    $(parent).append(l)
    return n
  }
  function tools() {
    const host = $('qTools')
    host.replaceChildren()
    if (isReport()) {
      host.append(
        button(
          '＋ 组分',
          () => {
            if (q.species.length >= 12) throw Error('最多 12 个组分')
            q.species.push(species())
            table()
            schedule()
          },
          'qNewSpecies',
        ),
        el('small', source.ids.length + ' 条曲线 · 窗口含两端'),
      )
      if (applied)
        host.append(button('上次报告设置', () => setMethod(q.method, { ...applied, method: q.method })))
    } else {
      if (q.method !== 'xy') {
        const b = button(
          source.o.mode === 'window'
            ? '读取区间测量'
            : source.o.mode === 'manual'
              ? '读取手动标注'
              : '读取所选曲线的峰',
          extract,
          'qExtract',
        )
        b.disabled = !source.ids.length
        host.append(b)
      }
      host.append(
        button(
          '＋ 行',
          () => {
            if (q.rows.length >= 20000) throw Error('已到 20000 行上限')
            q.rows.push(initial())
            page = Math.floor((q.rows.length - 1) / size)
            table()
            $('qTable').scrollTop = $('qTable').scrollHeight
          },
          'qAdd',
        ),
      )
      if (q.method === 'external')
        host.append(
          button('＋ 未知样品', () => {
            if (q.rows.length >= 20000) throw Error('已到行数上限')
            q.rows.push({ ...initial(), role: 'sample' })
            page = Math.floor((q.rows.length - 1) / size)
            table()
            $('qTable').scrollTop = $('qTable').scrollHeight
          }),
        )
      const spacer = el('span', '')
      spacer.className = 'spacer'
      host.append(
        spacer,
        button('清空表格', () => {
          if (q.rows.some((r) => r.y !== '') && !confirm('清空当前表格？原始曲线不受影响。')) return
          q.rows = defaultSheet(q.method).rows
          delete q.source
          page = 0
          table()
          schedule()
        }),
      )
    }
  }
  function setup() {
    $('qSettings').replaceChildren()
    $('qLabelFields').replaceChildren()
    if (isReport()) {
      control('quantity', '结果', { height: '信号', concentration: '浓度' }, 'qSettings', true)
      control('signal', '信号', signals)
      control('shape', '峰形', shape)
      control('scale', '窗口', { rhe: 'RHE', reference: '原始参比' })
      control('polarity', '方向', { scan: '随扫描方向', up: '向上', down: '向下' })
      control('segment', '扫描段').title = '0 表示全部扫描段'
      control('width', '搜索宽度 / V')
      control(
        'policy',
        '窗口内',
        { first: '第一个峰', largest: '绝对值最大峰', index: '指定序号' },
        'qSettings',
        true,
      )
      if (q.policy === 'index') control('ordinal', '第几个峰')
      control('unit', '信号前缀', units)
      control('absolute', '取绝对值', true)
      if (q.quantity === 'concentration') control('xunit', '浓度单位')
      text(
        'qExplain',
        '扫描段填 0 表示全部。峰位窗口用所选标度下的伏特值。斜率、截距和信号单位须与标定时相同。' +
          (q.method === 'time' ? ' 横轴按最早实验时间计秒。' : ' 横轴按选中的文件顺序。'),
      )
    } else {
      const allowed =
        q.method === 'xy'
          ? ['none', 'linear', 'weighted', 'origin']
          : q.method === 'volume'
            ? ['linear', 'weighted']
            : isAdd()
              ? ['chi21', 'linear', 'weighted']
              : ['chi21', 'linear', 'weighted', 'origin']
      control('rule', '回归', Object.fromEntries(allowed.map((k) => [k, rules[k]])), 'qSettings', true)
      control('xunit', q.method === 'xy' ? 'X 单位' : '浓度单位')
      control('yunit', q.method === 'xy' ? 'Y 单位' : '信号单位')
      if (q.method === 'volume') {
        control('stock', '标准液浓度')
        control('initial', '原样体积 / mL')
      }
      if (q.method !== 'xy') {
        control('field', '从曲线提取', quantityUnits, 'qSettings', true)
        if (q.field === 'current') control('unit', '提取单位', units)
        control('absolute', '提取绝对值', true)
      }
      const ruleNote =
        q.rule === 'chi21'
          ? isAdd()
            ? '加标两次及以上，未加标点计 1001 份。'
            : '标准点 3–6 个，未知样品单独计算。'
          : ''
      const methodNote = {
        external: '未知样品只填信号，最终浓度乘以稀释倍数。',
        addition: '填写累计增加的浓度。首行须为未加标样品，假定体积变化可忽略。',
        volume: '填写累计加标体积，首行为 0。按总体积修正响应，假定没有取样。',
        xy: '按输入顺序绘图。',
      }[q.method]
      text('qExplain', methodNote + ruleNote + ' 可从 Excel 复制两列，粘贴到第一行横坐标。')
    }
    if (!isReport()) {
      control('xlabel', '横轴标题', null, 'qLabelFields')
      control('ylabel', '纵轴标题', null, 'qLabelFields')
    }
    control('title', '图标题', null, 'qLabelFields')
    control('note', '实验备注', null, 'qLabelFields')
    $('qChi').hidden = q.method === 'volume'
    $('qUse').hidden = ['volume', 'addition', 'xy'].includes(q.method)
    text('qUse', isReport() ? '应用至分析' : '带入多组分报告')
    tools()
  }
  function cols() {
    const names = column('name', isReport() ? '组分' : '样品')
    if (isReport()) {
      const arr = [names, column('low', '下限 / V'), column('high', '上限 / V')]
      if (q.quantity === 'concentration') arr.push(column('slope', '斜率'), column('intercept', '截距'))
      return arr
    }
    const arr = [names]
    if (q.method === 'external') arr.push(column('role', '用途', 74))
    if (q.rows.some((r) => r.choices?.length)) arr.push(column('choices', '峰位 / 区间', 130))
    arr.push(
      column('x', { external: '浓度', addition: '累计浓度', volume: '累计 / mL', xy: 'X' }[q.method]),
      column('y', q.method === 'xy' ? 'Y' : '信号'),
    )
    if (q.rule === 'weighted') arr.push(column('weight', '权重', 54))
    if (q.method === 'external') arr.push(column('dilution', '稀释倍数', 64))
    return arr
  }
  function setY(r, v) {
    if (r.choices?.length && Number(v) !== r.choices[r.pick]?.y) {
      r.origin = (r.origin || '') + ' · 手动修改信号'
      r.pick = -1
    }
    r.y = v
  }
  function table() {
    const items = isReport() ? q.species : q.rows
    const sheet = el('table', ''),
      c = cols(),
      head = sheet.createTHead().insertRow()
    page = Math.max(0, Math.min(page, Math.ceil(items.length / size) - 1))
    for (const { label, width } of [column('n', '序', 33), ...c, column('del', '', 29)]) {
      const cell = el('th', label)
      if (width) cell.style.width = width + 'px'
      head.append(cell)
    }
    sheet.style.minWidth = c.reduce((w, d) => w + (d.width || 92), 62) + 'px'
    const body = sheet.createTBody()
    items.slice(page * size, (page + 1) * size).forEach((r, j) => {
      const i = j + page * size,
        tr = body.insertRow()
      tr.className = r.role || ''
      tr.insertCell().textContent = i + 1
      for (const { key, label } of c) {
        const td = tr.insertCell()
        let field
        if (key === 'role') {
          field = select(Object.entries(role))
          field.value = r.role
          field.onchange = () => {
            r.role = field.value
            table()
            schedule()
          }
        } else if (key === 'choices') {
          if (!r.choices?.length) {
            td.textContent = r.missing ? '未检出' : '—'
            continue
          }
          field = select([['-1', '手动'], ...r.choices.map((p, n) => [n, p.location])])
          field.value = String(r.pick ?? 0)
          field.onchange = () => {
            r.pick = +field.value
            if (r.pick >= 0) {
              const p = r.choices[r.pick]
              r.y = p.y
              r.origin = p.origin
            }
            table()
            schedule()
          }
        } else {
          field = el('input', '')
          const na =
            (r.role === 'sample' && key === 'x') ||
            (r.role !== 'sample' && key === 'dilution') ||
            (r.role === 'sample' && key === 'weight')
          if (na) {
            field.readOnly = true
            field.tabIndex = -1
            field.value = '—'
          } else {
            field.value = r[key] ?? ''
            if (typeof r[key] === 'number') {
              field.value = fmt(r[key], 8)
              field.onfocus = () => {
                field.value = String(r[key])
                field.select()
              }
              field.onblur = () => {
                if (typeof r[key] === 'number') field.value = fmt(r[key], 8)
              }
            }
            field.oninput = () => {
              if (key === 'y') {
                setY(r, field.value)
                const sel = tr.querySelector('[data-col=choices]')
                if (sel && r.pick === -1) sel.value = '-1'
              } else r[key] = field.value
              schedule()
            }
            if (!isReport()) field.onpaste = (e) => paste(e, i, key)
            field.onkeydown = (e) => {
              if (!['Enter', 'ArrowUp', 'ArrowDown'].includes(e.key)) return
              e.preventDefault()
              const next = i + (e.key === 'ArrowUp' ? -1 : 1)
              if (next < 0 || next >= items.length) return
              if (Math.floor(next / size) !== page) {
                page = Math.floor(next / size)
                table()
              }
              $('qTable')
                .querySelector('[data-row="' + next + '"][data-col="' + key + '"]')
                ?.focus()
            }
          }
        }
        field.dataset.col = key
        field.dataset.row = i
        field.title = key === 'y' && r.origin ? r.origin : String(r[key] ?? label)
        field.setAttribute('aria-label', '第' + (i + 1) + '行 ' + label)
        td.append(field)
      }
      const del = button('×', () => {
        if (items.length <= 1) throw Error('请至少保留一行')
        items.splice(i, 1)
        table()
        schedule()
      })
      del.title = '删除此行'
      tr.insertCell().append(del)
    })
    const scroll = $('qTable').scrollTop
    $('qTable').replaceChildren(sheet)
    $('qTable').scrollTop = scroll
    const paging = $('qPaging')
    paging.hidden = items.length <= size
    if (!paging.hidden) {
      paging.replaceChildren(
        button('上一页', () => {
          page--
          table()
        }),
        el(
          'small',
          '第 ' + (page + 1) + ' / ' + Math.ceil(items.length / size) + ' 页　·　' + items.length + ' 行',
        ),
        button('下一页', () => {
          page++
          table()
        }),
      )
      paging.firstChild.disabled = !page
      paging.lastChild.disabled = (page + 1) * size >= items.length
    }
  }

  function paste(event, start, key) {
    const raw = event.clipboardData.getData('text/plain')
    if (!/[\r\n\t,，]/.test(raw) || !['x', 'y', 'name'].includes(key)) return
    event.preventDefault()
    const rows = raw
      .trimEnd()
      .split(/\r?\n/)
      .map((l) => l.split(l.includes('\t') ? '\t' : /[,，]/).map((v) => v.trim()))
    const keys = { name: ['name', 'x', 'y', 'weight'], x: ['x', 'y', 'weight'], y: ['y'] }[key]
    if (rows.length + start > 20000) return notice('粘贴范围超过 20000 行', true)
    if (rows.some((r) => r.length > keys.length))
      return notice('列数过多，请从样品列粘贴名称与 X、Y，或从横坐标粘贴 X、Y', true)
    if (
      rows.some((r) => r.some((v, k) => keys[k] !== 'name' && v !== '' && !Number.isFinite(Number(v))))
    ) {
      return notice('粘贴内容里含表头或非数字，原表已保留', true)
    }
    if (
      rows.some((row, i) => q.rows[start + i]?.y !== '' && q.rows[start + i]?.y != null) &&
      !confirm('替换粘贴范围内已有的读数？')
    )
      return
    rows.forEach((row, i) => {
      const entry = (q.rows[start + i] ??= initial())
      row.forEach((v, k) => {
        if (keys[k] === 'y') setY(entry, v)
        else entry[keys[k]] = v
      })
      if (keys.includes('x') && entry.x !== '') entry.role = 'standard'
    })
    table()
    schedule()
    notice('已粘贴 ' + rows.length + ' 行')
  }
  async function extract() {
    const sheet = q
    const result = await api('quantExtract', {
      ...source,
      q: { field: q.field, unit: q.unit, absolute: q.absolute },
    })
    if (sheet !== q || !$('quantBox').open) return
    const existing = q.rows.filter((r) => r.y !== '')
    if (
      existing.length &&
      !confirm('用当前曲线更新响应列？原有的浓度和行顺序会保留，请核对样品对应关系。')
    )
      return
    const rows = q.rows.map((r) => ({ ...r }))
    result.rows.forEach(({ name, choices }, i) => {
      const r = (rows[i] ??= initial())
      r.name = name
      r.choices = choices
      r.pick = 0
      r.missing = !choices.length
      r.y = choices[0]?.y ?? ''
      r.origin = choices[0]?.origin ?? ''
      if (!choices.length) r.role = 'skip'
      else if (!existing.length && r.x === '') r.role = 'standard'
    })
    for (const r of rows.slice(result.rows.length)) {
      if (r.choices) {
        r.y = ''
        r.choices = []
        r.origin = ''
        r.role = 'skip'
      }
    }
    q.rows = rows
    q.yunit = result.unit
    q.source = { field: q.field, absolute: q.absolute, unit: q.yunit }
    q.ylabel =
      q.field === 'charge'
        ? 'Charge'
        : q.field === 'area'
          ? 'Peak integral'
          : source.o.mode === 'window' && files[source.ids[0]]?.[1] === 't'
            ? 'Mean current'
            : 'Peak current'
    const multiple = result.rows.filter((d) => d.choices.length > 1).length
    const none = result.rows.filter((d) => !d.choices.length).length
    notice(
      '已读 ' +
        result.rows.length +
        ' 条　·　' +
        multiple +
        ' 条有多个峰，默认取第一个　·　' +
        none +
        ' 条未检出',
    )
    page = 0
    setup()
    table()
    schedule()
  }
  function stats(result) {
    const s = result.stats,
      host = $('qResults')
    const row = el('div', '')
    row.className = 'statRow'
    function stat(k, v, title) {
      const d = el('div', '')
      d.title = title ?? ''
      d.append(el('small', k), el('strong', v))
      row.append(d)
    }
    if (s.value != null) stat('原样浓度', fmt(s.value) + ' ' + q.xunit)
    if (s.m != null) {
      stat('斜率', fmt(s.m), s.slopeSE == null ? '' : '标准误 ' + fmt(s.slopeSE))
      stat('截距', fmt(s.b), s.interceptSE == null ? '' : '标准误 ' + fmt(s.interceptSE))
      stat('r', fmt(s.r))
      stat('R²', fmt(s.r2))
    }
    stat(isReport() ? '有效结果' : '有效点数', isReport() ? s.n + ' / ' + s.total : s.n)
    host.replaceChildren(row)
    if (isReport() || q.method === 'external') {
      const tab = el('table', '')
      function line(vals, header = false) {
        const tr = tab.insertRow()
        vals.forEach((v) => {
          const td = el(header ? 'th' : 'td', v)
          td.title = v
          tr.append(td)
        })
      }
      const report = isReport()
      const details = result.entries.filter((d) => report || d.role === 'sample')
      if (details.length) {
        line(
          report
            ? [
                '文件',
                '组分',
                q.method === 'time' ? '秒' : '位置 / V',
                s.unit,
                ...(q.quantity === 'concentration' ? [q.xunit] : []),
                '说明',
              ]
            : ['样品', '反推浓度', '稀释倍数', '原样 / ' + q.xunit, '提示'],
          true,
        )
        for (const d of details.slice(0, 300)) {
          if (report)
            line([
              d.name,
              d.species,
              fmt(q.method === 'time' ? d.seconds : d.E),
              fmt(d.response),
              ...(q.quantity === 'concentration' ? [fmt(d.concentration)] : []),
              d.warning || '',
            ])
          else line([d.name, fmt(d.x), fmt(d.dilution), fmt(d.concentration), d.warning || ''])
        }
        host.append(tab)
        if (details.length > 300) host.append(el('p', '仅显示前 300 行，导出包含所有结果。'))
      }
    }
    if (!isReport() && s.m != null) {
      const txt = [
        ['RMSE', s.rmse],
        ['斜率标准误', s.slopeSE],
        ['截距标准误', s.interceptSE],
      ].filter(([l, v]) => v != null)
      host.append(el('p', txt.map(([l, v]) => l + ' ' + fmt(v, 4)).join('　')))
    }
    for (const note of result.notes.slice(1, isReport() ? 4 : 7)) {
      if (note.startsWith('原样浓度 ')) continue
      const n = el('p', note)
      n.className = note.includes('外推') || note.includes('请检查') ? 'qWarn' : ''
      host.append(n)
    }
  }
  function schedule() {
    const id = ++rev
    clearTimeout(timer)
    cached = null
    $('qExport').disabled = true
    $('qUse').disabled = true
    $('qImage').hidden = true
    $('qEmpty').hidden = false
    text('qEmpty', '计算中…')
    $('qResults').replaceChildren()
    if (
      !isReport() &&
      q.rows.filter((r) => r.y !== '' && r.x !== '' && r.role === 'standard').length < 2
    ) {
      text('qEmpty', '填写标准值和信号，曲线会显示在这里。')
      if (q.method === 'xy') text('qEmpty', '输入或粘贴两列坐标，即可预览曲线。')
      else if (q.rows.some((r) => r.y !== '')) text('qEmpty', '已读取信号，请填写对应的标准值。')
      return
    }
    if (isReport() && q.species.every((s) => s.low === '' && s.high === '')) {
      text('qEmpty', '填写组分的峰位范围。\n窗口中的候选峰会按所选规则提取。')
      return
    }
    timer = setTimeout(async () => {
      try {
        const r = await api('quantPreview', { ...source, q })
        if (id !== rev) return
        cached = r
        stats(r)
        if (r.img) {
          $('qImage').src = 'data:image/svg+xml;base64,' + r.img
          $('qImage').hidden = false
          $('qEmpty').hidden = true
        } else text('qEmpty', '没有有效结果，请核对窗口、方向和扫描段。')
        $('qExport').disabled = false
        $('qUse').disabled = !r.img || (!isReport() && !r.stats.m)
      } catch (e) {
        if (id === rev) text('qEmpty', e.message)
      }
    }, 210)
  }
  async function apply() {
    if (!cached) return
    if (!isReport()) {
      if (
        (q.source?.field ?? q.field) !== 'current' ||
        !Object.hasOwn(units, q.yunit) ||
        (q.source && q.source.unit !== q.yunit)
      )
        throw Error('报告使用峰高，请用电流单位的峰高建立外标曲线')
      const o = source.o,
        s = cached.stats
      const sp = species()
      sp.slope = s.m
      sp.intercept = s.b
      const kind = o.mode === 'manual' ? o.handShape : o.peakShape
      const tech = files[source.ids[0]]?.[4]
      const shape = ['gaussian', 'diffusion', 'sigmoid'].includes(kind)
        ? kind
        : tech === 'NPV'
          ? 'sigmoid'
          : ['DPV', 'DNPV', 'SWV', 'ACV', 'SHACV'].includes(tech)
            ? 'gaussian'
            : 'diffusion'
      if (
        sheets.report?.species.some((r) => r.low !== '') &&
        !confirm('将新外标曲线带入报告并重建组分表？')
      )
        return
      setMethod('report', {
        species: [sp],
        unit: q.yunit,
        xunit: q.xunit,
        quantity: 'concentration',
        shape,
        width: o.searchWidth || 0.5,
        absolute: q.source?.absolute ?? q.absolute,
        polarity: o.peakSign || 'scan',
      })
      notice('已带入斜率和截距。请核对所选样品、窗口、电流方向和取绝对值设置。')
      return
    }
    if (!source.ids.length) throw Error('没有可应用的曲线')
    applied = clone(q)
    close()
    mode('report')
    switchView('curve')
    panel(false)
  }
  async function open(take = false) {
    if (playing) throw Error('结束记录后可编辑报告，已应用的窗口会随数据刷新')
    if (watching) await stop()
    source = payload()
    const yes = take && source.o.mode !== 'report'
    notice('')
    $('quantBox').showModal()
    if (source.o.mode === 'report' && applied) setMethod(applied.method, applied)
    else if (yes) setMethod('external')
    else setMethod(currentKey)
    if (yes) await extract()
  }
  function close() {
    clearTimeout(timer)
    rev++
    $('quantBox').close()
  }
  function attach() {
    bind('quant', () => open())
    bind('toQuant', () => open(true))
    $('quantBox').oncancel = (e) => {
      e.preventDefault()
      close()
    }
    $('qClose').onclick = close
    $('qMethod').onchange = () => {
      notice('')
      setMethod($('qMethod').value)
    }
    $('qLoad').onclick = wrap(async () => {
      const r = await api('quantOpen')
      if (!r) return
      const key = r.config.method
      if (
        sheets[key]?.rows?.some((row) => row.y !== '') &&
        !confirm('载入文件会替换当前' + values[key] + '表格。继续吗？')
      )
        return
      setMethod(key, r.config)
      notice(r.notice)
    })
    for (const [id, format] of [
      ['qSave', 'json'],
      ['qChi', 'chi'],
    ])
      $(id).onclick = wrap(async () => {
        const r = await api('quantSave', { format, q })
        notice(r + (format === 'chi' ? '　·　旧格式保留原厂支持的数值字段，其他信息请用 JSON。' : ''))
      })
    $('qUse').onclick = wrap(apply)
    $('qExport').onclick = wrap(async () =>
      notice(await api('quantDownload', { ...source, q, format: $('qFormat').value })),
    )
  }
  function render(entries) {
    text('plotName', applied?.method === 'time' ? '时间趋势' : '多组分报告')
    text('resultTitle', '报告明细')
    for (const r of entries.slice(0, 150)) {
      const a = el('article', '')
      a.append(el('b', r.name + '　·　' + r.species))
      if (r.E != null) {
        a.append(el('span', fmt(r.E) + ' V　·　' + fmt(r.response) + ' ' + r.unit))
        if (r.concentration != null)
          a.append(el('strong', fmt(r.concentration) + ' ' + r.concentrationUnit))
      }
      if (r.warning) a.append(el('small', r.warning))
      $('notes').append(a)
    }
    text('hint', '报告明细和取峰位置可一并导出 Excel。')
  }
  return {
    attach,
    open,
    render,
    get: () => applied,
    restore: (o) => {
      applied = clone(o)
    },
  }
})()
