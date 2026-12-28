'use strict'
const panelView = (() => {
  let previous = null
  const cloneList = (xs) => xs.map((e) => ({ ...e }))
  function open() {
    if (!files.length) throw Error('请先导入数据')
    const stamp = JSON.stringify(files)
    const prior = previous?.stamp === stamp ? previous : null
    const entry = (id) => ({ id, title: '', mode: 'raw', basis: 'default', offset: '' })
    const chosen = checked()
    if (!chosen.length) chosen.push(0)
    let entries = chosen.map(entry)
    if (entries.length === 1 && files[chosen[0]][1] === 'Z') {
      entries.push({ ...entry(chosen[0]), mode: 'bode' }, { ...entry(chosen[0]), mode: 'negative' })
    }
    const desk = el('div', '')
    desk.id = 'multiDesk'
    const top = el('div', '')
    top.id = 'panelTools'
    const layout = select([
      ['2x2', '2 列 × 2 行'],
      ['2x1', '2 列 × 1 行'],
      ['1x2', '1 列 × 2 行'],
      ['3x1', '3 列 × 1 行'],
      ['3x2', '3 列 × 2 行'],
      ['2x3', '2 列 × 3 行'],
    ])
    layout.id = 'panelLayout'
    if (entries.length === 3) layout.value = '3x1'
    const shared = select([
      ['none', '分别缩放'],
      ['both', '共用 X 和 Y'],
      ['x', '共用 X 轴'],
      ['y', '共用 Y 轴'],
    ])
    shared.title = '仅合并同一标度和单位的轴'
    shared.id = 'panelShared'
    const colors = select([
      ['color', '按图着色'],
      ['black', '统一单色'],
    ])
    const numbers = select([
      ['on', '自动编号'],
      ['off', '取消编号'],
    ])
    const basis = select([
      ['raw', '参比电位 → RHE'],
      ['rhe', '原数据已是 RHE'],
      ['original', '保留参比电位'],
    ])
    basis.value = $('options').elements.basis.value
    const filters = el('div', ''),
      plots = el('div', ''),
      add = el('div', '')
    add.id = 'panelAdd'
    filters.id = 'panelFilters'
    plots.id = 'panelPlots'
    const query = el('input', '')
    query.type = 'search'
    query.placeholder = '查找文件、方法或通道'
    const target = select([])
    target.id = 'panelSource'
    const list = el('div', '')
    list.id = 'panelSelection'
    const count = el('span', ''),
      extra = el('p', '')
    const image = el('img', '')
    image.alt = '并排分图'
    image.id = 'panelImage'
    const empty = el('p', '')
    const stage = el('div', '')
    stage.append(image, empty)
    const bar = el('div', '')
    bar.id = 'panelFooter'
    const indicator = el('strong', '')
    let page = 0,
      pages = 1,
      id = 0,
      timeout
    const back = btn('上一页', () => {
      if (page) {
        page--
        refresh()
      }
    })
    const forward = btn('下一页', () => {
      if (page + 1 < pages) {
        page++
        refresh()
      }
    })
    const save = async (format) => {
      text('feedback', '正在生成文件…')
      text('feedback', await api('panels', { ...config(), format }))
    }
    const outputs = [
      btn('复制此页', () => appearanceUI.copy(image)),
      btn('SVG', () => save('svg')),
      btn('PNG', () => save('png')),
      btn('全部导出 PDF', () => save('pdf')),
    ]
    outputs.at(-1).className = 'primary'
    bar.append(back, indicator, forward, el('span', ''), ...outputs)
    plots.append(stage, bar)
    function config() {
      const area = $('area').value.trim()
      return {
        grid: layout.value,
        share: shared.value,
        colors: colors.value === 'color',
        number: numbers.value === 'on',
        basis: basis.value,
        ref: ref(),
        area,
        style: paper(),
        page,
        entries: entries.map((t) => ({ ...t, basis: t.basis === 'default' ? basis.value : t.basis })),
      }
    }
    const perPage = () => layout.value.split('x').reduce((p, k) => p * Number(k), 1)
    function refresh() {
      const current = ++id
      clearTimeout(timeout)
      const n = entries.length,
        per = perPage()
      count.textContent = '分图 · ' + n + ' / 120'
      pages = Math.max(1, Math.ceil(n / per))
      page = Math.max(0, Math.min(page, pages - 1))
      back.disabled = !page
      forward.disabled = page >= pages - 1
      indicator.textContent = page + 1 + ' / ' + pages
      for (const [i, row] of Array.from(list.children).entries())
        row.classList.toggle('here', Math.floor(i / per) === page)
      for (const button of outputs) button.disabled = true
      image.hidden = true
      text('feedback', '')
      empty.textContent = n ? '正在排图…' : '选择左侧通道，加入分图'
      empty.hidden = false
      if (!n) return
      timeout = setTimeout(async () => {
        if (!desk.isConnected || !$('box').open) return
        try {
          const opt = config()
          const result = await api('panels', opt)
          if (current !== id || !desk.isConnected) return
          previous = { stamp, ...opt, entries: cloneList(entries) }
          image.src = 'data:image/svg+xml;base64,' + result.image
          await image.decode()
          if (current !== id) return
          image.hidden = false
          empty.hidden = true
          result.details.forEach(({ shift, labels }, i) => {
            const desc = list.children[i].querySelector('small')
            desc.textContent = shift ? 'RHE = E + (' + Number(shift).toFixed(4) + ') V' : labels[1]
            desc.title = labels.join(' / ')
          })
          for (const button of outputs) button.disabled = false
        } catch (e) {
          if (current === id) {
            empty.textContent = e.message
            empty.hidden = false
          }
        }
      }, 160)
    }
    function draw() {
      list.replaceChildren()
      for (const [i, t] of entries.entries()) {
        const [name, kind] = files[t.id],
          row = el('section', ''),
          head = el('div', '')
        const tag = btn(i + 1 + '　' + name, () => {
          page = Math.floor(i / perPage())
          refresh()
        })
        tag.title = name
        const swap = (delta) => {
          const j = i + delta
          ;[entries[i], entries[j]] = [entries[j], entries[i]]
          page = Math.floor(j / perPage())
          draw()
        }
        const up = btn('↑', () => swap(-1)),
          down = btn('↓', () => swap(1))
        up.disabled = !i
        down.disabled = i === entries.length - 1
        const remove = btn('×', () => {
          entries.splice(i, 1)
          draw()
        })
        remove.title = '移出分图'
        head.append(tag, up, down, remove)
        const title = el('input', '')
        title.maxLength = 52
        title.placeholder = '图题 · 默认按文件名'
        title.value = t.title
        title.oninput = () => {
          t.title = title.value
          refresh()
        }
        row.append(head, title)
        if (kind === 'Z') {
          const mode = select([
            ['raw', 'Nyquist'],
            ['bode', 'Bode · 幅值'],
            ['negative', 'Bode · 负相位'],
            ['phase', 'Bode · 相位'],
          ])
          mode.value = t.mode
          mode.onchange = () => {
            t.mode = mode.value
            refresh()
          }
          row.append(mode)
        }
        if (['E', 'ZE', 'V'].includes(kind)) {
          const chosen = select([
            ['default', '同上方标度'],
            ['original', '保留参比电位'],
            ['rhe', '原数据已是 RHE'],
            ['offset', '指定到 RHE 的总偏移 / V'],
          ])
          const custom = el('input', '')
          custom.placeholder = '加到原始电位的 V 数'
          custom.value = t.offset
          chosen.value = t.basis
          custom.hidden = t.basis !== 'offset'
          chosen.onchange = () => {
            t.basis = chosen.value
            custom.hidden = t.basis !== 'offset'
            refresh()
          }
          custom.oninput = () => {
            t.offset = custom.value.trim()
            refresh()
          }
          row.append(chosen, custom)
        }
        row.append(el('small', ''))
        list.append(row)
      }
      refresh()
    }
    function populate() {
      const k = query.value.toLowerCase().trim()
      target.replaceChildren()
      files.forEach(([name, type, n, rate, method], i) => {
        const text = (method || types[type]) + ' · ' + name
        if (text.toLowerCase().includes(k)) target.add(new Option(text, i))
      })
    }
    query.oninput = populate
    populate()
    const push = btn('加入分图', () => {
      if (target.value === '') throw Error('未找到该通道')
      if (entries.length >= 120) throw Error('单次最多比较 120 幅分图')
      entries.push(entry(+target.value))
      page = Math.floor((entries.length - 1) / perPage())
      draw()
      list.scrollTop = list.scrollHeight
    })
    const reset = btn('清空选择', () => {
      entries = []
      draw()
    })
    const tools = el('div', '')
    const use = btn('加入筛选结果', () => {
      const ids = Array.from(target.options, (o) => Number(o.value)).filter(
        (i) => !entries.some((e) => e.id === i),
      )
      if (ids.length + entries.length > 120) throw Error('超过 120 幅，请再缩小筛选范围')
      entries.push(...ids.map(entry))
      draw()
    })
    tools.append(count, reset)
    const addRow = el('div', '')
    addRow.append(push, use)
    add.append(query, target, addRow)
    const more = btn('上次排图', () => {
      entries = cloneList(prior.entries)
      layout.value = prior.grid
      shared.value = prior.share
      colors.value = prior.colors ? 'color' : 'black'
      numbers.value = prior.number ? 'on' : 'off'
      basis.value = prior.basis
      page = prior.page
      draw()
    })
    more.disabled = !prior
    top.append(layout, shared, colors, numbers, basis, more)
    extra.textContent =
      '各图取原始通道，电极面积和参比条件沿用当前工作区。共用范围只合并同标度、同单位的坐标。'
    filters.append(add, tools, list, extra)
    desk.append(top, filters, plots)
    top.onchange = () => {
      page = 0
      refresh()
    }
    dialog('并排比较', [desk])
    $('box').addEventListener(
      'close',
      () => {
        id++
        clearTimeout(timeout)
      },
      { once: true },
    )
    draw()
  }
  return { open }
})()
