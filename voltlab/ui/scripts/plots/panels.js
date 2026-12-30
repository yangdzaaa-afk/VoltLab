'use strict'

const panelsText = (zh, en) =>
  typeof uiLanguage === 'undefined' ? zh : uiLanguage.label(zh, en)
const panelView = (() => {
  let previous = null
  const cloneList = (xs) => xs.map((e) => ({ ...e }))
  function open() {
    if (!files.length) throw Error(panelsText('请先导入数据', 'Import data first'))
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
      ['2x2', panelsText('2 列 × 2 行', '2 cols × 2 rows')],
      ['2x1', panelsText('2 列 × 1 行', '2 cols × 1 row')],
      ['1x2', panelsText('1 列 × 2 行', '1 col × 2 rows')],
      ['3x1', panelsText('3 列 × 1 行', '3 cols × 1 row')],
      ['3x2', panelsText('3 列 × 2 行', '3 cols × 2 rows')],
      ['2x3', panelsText('2 列 × 3 行', '2 cols × 3 rows')],
    ])
    layout.id = 'panelLayout'
    if (entries.length === 3) layout.value = '3x1'
    const shared = select([
      ['none', panelsText('分别缩放', 'Independent scales')],
      ['both', panelsText('共用 X 和 Y', 'Shared X and Y')],
      ['x', panelsText('共用 X 轴', 'Shared X')],
      ['y', panelsText('共用 Y 轴', 'Shared Y')],
    ])
    shared.title = panelsText('仅合并同一标度和单位的轴', 'Share axes only with the same scale and units')
    shared.id = 'panelShared'
    const colors = select([
      ['color', panelsText('按图着色', 'Color by panel')],
      ['black', panelsText('统一单色', 'Monochrome')],
    ])
    const numbers = select([
      ['on', panelsText('自动编号', 'Automatic numbering')],
      ['off', panelsText('取消编号', 'No numbering')],
    ])
    const basis = select([
      ['raw', panelsText('参比电位 → RHE', 'Reference potential → RHE')],
      ['rhe', panelsText('原数据已是 RHE', 'Data already vs RHE')],
      ['original', panelsText('保留参比电位', 'Keep reference potential')],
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
    query.placeholder = panelsText('查找文件、方法或通道', 'Find files, methods or channels')
    const target = select([])
    target.id = 'panelSource'
    const list = el('div', '')
    list.id = 'panelSelection'
    const count = el('span', ''),
      extra = el('p', '')
    const image = el('img', '')
    image.alt = panelsText('并排分图', 'Side-by-side panels')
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
    const back = btn(panelsText('上一页', 'Previous page'), () => {
      if (page) {
        page--
        refresh()
      }
    })
    const forward = btn(panelsText('下一页', 'Next page'), () => {
      if (page + 1 < pages) {
        page++
        refresh()
      }
    })
    const save = async (format) => {
      text('feedback', panelsText('正在生成文件…', 'Generating file…'))
      text('feedback', await api('panels', { ...config(), format }))
    }
    const outputs = [
      btn(panelsText('复制此页', 'Copy this page'), () => appearanceUI.copy(image)),
      btn('SVG', () => save('svg')),
      btn('PNG', () => save('png')),
      btn(panelsText('全部导出 PDF', 'Export all as PDF'), () => save('pdf')),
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
      count.textContent = panelsText('分图 · ', 'Panels · ') + n + ' / 120'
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
      empty.textContent = n ? panelsText('正在排图…', 'Rendering panels…') : panelsText('选择左侧通道，加入分图', 'Select channels on the left to add panels')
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
        remove.title = panelsText('移出分图', 'Remove panel')
        head.append(tag, up, down, remove)
        const title = el('input', '')
        title.maxLength = 52
        title.placeholder = panelsText('图题 · 默认按文件名', 'Title · uses filename by default')
        title.value = t.title
        title.oninput = () => {
          t.title = title.value
          refresh()
        }
        row.append(head, title)
        if (kind === 'Z') {
          const mode = select([
            ['raw', 'Nyquist'],
            ['bode', panelsText('Bode · 幅值', 'Bode · magnitude')],
            ['negative', panelsText('Bode · 负相位', 'Bode · negative phase')],
            ['phase', panelsText('Bode · 相位', 'Bode · phase')],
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
            ['default', panelsText('同上方标度', 'Use the scale above')],
            ['original', panelsText('保留参比电位', 'Keep reference potential')],
            ['rhe', panelsText('原数据已是 RHE', 'Data already vs RHE')],
            ['offset', panelsText('指定到 RHE 的总偏移 / V', 'Total offset to RHE / V')],
          ])
          const custom = el('input', '')
          custom.placeholder = panelsText('加到原始电位的 V 数', 'Voltage added to raw potential / V')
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
    const push = btn(panelsText('加入分图', 'Add panel'), () => {
      if (target.value === '') throw Error(panelsText('未找到该通道', 'Channel not found'))
      if (entries.length >= 120) throw Error(panelsText('单次最多比较 120 幅分图', 'Compare at most 120 panels at once'))
      entries.push(entry(+target.value))
      page = Math.floor((entries.length - 1) / perPage())
      draw()
      list.scrollTop = list.scrollHeight
    })
    const reset = btn(panelsText('清空选择', 'Clear selection'), () => {
      entries = []
      draw()
    })
    const tools = el('div', '')
    const use = btn(panelsText('加入筛选结果', 'Add filtered results'), () => {
      const ids = Array.from(target.options, (o) => Number(o.value)).filter(
        (i) => !entries.some((e) => e.id === i),
      )
      if (ids.length + entries.length > 120) throw Error(panelsText('超过 120 幅，请再缩小筛选范围', 'More than 120 panels; narrow the filter'))
      entries.push(...ids.map(entry))
      draw()
    })
    tools.append(count, reset)
    const addRow = el('div', '')
    addRow.append(push, use)
    add.append(query, target, addRow)
    const more = btn(panelsText('上次排图', 'Previous layout'), () => {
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
      panelsText('各图取原始通道，电极面积和参比条件沿用当前工作区。共用范围只合并同标度、同单位的坐标。', 'Panels use raw channels and the current workspace area and reference conditions. Shared ranges require equal scales and units.')
    filters.append(add, tools, list, extra)
    desk.append(top, filters, plots)
    top.onchange = () => {
      page = 0
      refresh()
    }
    dialog(panelsText('并排比较', 'Compare panels'), [desk])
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
