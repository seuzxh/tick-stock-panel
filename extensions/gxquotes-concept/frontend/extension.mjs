/**
 * GXQuotes 中焯概念板块运行时页面包（Page Pack SDK v1 自包含 ES 模块）。
 *
 * 契约对齐：
 * - id 与 extension.yaml 保持一致："gxquotes.concept"
 * - 独立路由：/gxquotes-concepts（不覆盖同花顺 /concept-analysis）
 * - 个股详情附加标签：stock-preview.tabs -> "中焯概念"（读取 ext_gn_gx 当前成分）
 * - 未支持能力（概念分时 10001、历史时点成分）在页面显式展示不可用原因，绝不静默降级或回退。
 */

const EXTENSION_ID = 'gxquotes.concept'
const EXT_CONFIG_ID = 'ext_gn_gx'

function fmtPct(decimalVal) {
  if (typeof decimalVal !== 'number' || !Number.isFinite(decimalVal)) return '—'
  const pct = decimalVal * 100
  const sign = pct > 0 ? '+' : ''
  return `${sign}${pct.toFixed(2)}%`
}

function fmtNum(val, digits = 2) {
  if (typeof val !== 'number' || !Number.isFinite(val)) return '—'
  return val.toFixed(digits)
}

function fmtAmount(val) {
  if (typeof val !== 'number' || !Number.isFinite(val)) return '—'
  const abs = Math.abs(val)
  if (abs >= 1e8) return `${(val / 1e8).toFixed(2)}亿`
  if (abs >= 1e4) return `${(val / 1e4).toFixed(1)}万`
  return val.toFixed(0)
}

function toneColor(val) {
  if (typeof val !== 'number' || !Number.isFinite(val) || val === 0) return 'var(--muted, #94a3b8)'
  return val > 0 ? '#ef4444' : '#22c55e'
}

function extractErrMessage(err) {
  if (!err) return '未知错误'
  if (typeof err === 'string') return err
  if (typeof err.message === 'string' && err.message) return err.message
  if (typeof err.detail === 'string' && err.detail) return err.detail
  return String(err)
}

function el(tag, style, text) {
  const node = document.createElement(tag)
  if (style) Object.assign(node.style, style)
  if (text !== undefined && text !== null) node.textContent = String(text)
  return node
}

function renderKlineSvg(bars, period) {
  const wrap = el('div', {
    border: '1px solid rgba(148,163,184,0.2)',
    borderRadius: '10px',
    padding: '12px',
    background: 'rgba(15,23,42,0.25)',
  })
  if (!Array.isArray(bars) || bars.length === 0) {
    wrap.textContent = '暂无概念指数 K 线数据'
    wrap.style.color = 'var(--muted, #94a3b8)'
    wrap.style.fontSize = '12px'
    return wrap
  }

  const width = 720
  const height = 210
  const padX = 36
  const padY = 18
  const lows = bars.map(b => b.low).filter(v => typeof v === 'number' && Number.isFinite(v))
  const highs = bars.map(b => b.high).filter(v => typeof v === 'number' && Number.isFinite(v))
  const minP = Math.min(...lows)
  const maxP = Math.max(...highs)
  const span = Math.max(maxP - minP, 1e-4)

  const ns = 'http://www.w3.org/2000/svg'
  const svg = document.createElementNS(ns, 'svg')
  svg.setAttribute('viewBox', `0 0 ${width} ${height}`)
  svg.style.width = '100%'
  svg.style.height = '210px'
  svg.style.display = 'block'

  const step = (width - padX * 2) / Math.max(bars.length, 1)
  const candleW = Math.max(2, Math.min(10, step * 0.65))
  const yOf = p => padY + (1 - (p - minP) / span) * (height - padY * 2)

  bars.forEach((b, idx) => {
    const cx = padX + idx * step + step / 2
    const yOpen = yOf(b.open)
    const yClose = yOf(b.close)
    const yHigh = yOf(b.high)
    const yLow = yOf(b.low)
    const up = b.close >= b.open
    const color = up ? '#ef4444' : '#22c55e'

    const wick = document.createElementNS(ns, 'line')
    wick.setAttribute('x1', String(cx))
    wick.setAttribute('x2', String(cx))
    wick.setAttribute('y1', String(yHigh))
    wick.setAttribute('y2', String(yLow))
    wick.setAttribute('stroke', color)
    wick.setAttribute('stroke-width', '1')
    svg.appendChild(wick)

    const body = document.createElementNS(ns, 'rect')
    const top = Math.min(yOpen, yClose)
    const bh = Math.max(1.5, Math.abs(yClose - yOpen))
    body.setAttribute('x', String(cx - candleW / 2))
    body.setAttribute('y', String(top))
    body.setAttribute('width', String(candleW))
    body.setAttribute('height', String(bh))
    body.setAttribute('fill', color)
    svg.appendChild(body)
  })

  wrap.appendChild(svg)

  const firstKey = bars[0].datetime || bars[0].date || ''
  const lastBar = bars[bars.length - 1]
  const lastKey = lastBar.datetime || lastBar.date || ''
  const footer = el('div', {
    display: 'flex',
    justifyContent: 'space-between',
    marginTop: '6px',
    fontSize: '11px',
    color: 'var(--muted, #94a3b8)',
  })
  footer.appendChild(el('span', null, `${period === '1m' ? '1分钟K（北京墙钟）' : '日K（原值点数，不复权）'}: ${firstKey} — ${lastKey}（共 ${bars.length} 根）`))
  footer.appendChild(el('span', null, `区间最低 ${fmtNum(minP)} / 最高 ${fmtNum(maxP)} 点 · 最新收 ${fmtNum(lastBar.close)} 点`))
  wrap.appendChild(footer)
  return wrap
}

function mountConceptPage(container, ctx) {
  let disposed = false
  let requestGeneration = 0
  const state = {
    status: null,
    catalog: [],
    catalogMeta: null,
    search: '',
    sortBy: 'change_pct',
    selectedCode: '',
    klinePeriod: 'daily',
    klineData: null,
    klineError: '',
    membersData: null,
    membersError: '',
    loadingCatalog: true,
    loadingDetail: false,
    syncingExt: false,
    syncNotice: '',
    pageError: '',
  }

  const root = el('div', {
    padding: '20px 24px',
    maxWidth: '1440px',
    margin: '0 auto',
    fontFamily: 'inherit',
    color: 'var(--foreground, #e2e8f0)',
  })
  container.innerHTML = ''
  container.appendChild(root)

  async function apiGet(path) {
    if (!ctx?.api?.extensionRequest) {
      throw new Error('当前宿主版本缺少 ctx.api.extensionRequest 能力桥')
    }
    return ctx.api.extensionRequest(EXTENSION_ID, path)
  }

  async function loadDetail(plateCode) {
    if (!plateCode || disposed) return
    const generation = ++requestGeneration
    const period = state.klinePeriod
    state.klineData = null
    state.membersData = null
    state.loadingDetail = true
    state.klineError = ''
    state.membersError = ''
    render()

    if (period === 'trend' || period === 'history_members') {
      const endpoint = period === 'trend'
        ? `/plates/${encodeURIComponent(plateCode)}/trend`
        : `/plates/${encodeURIComponent(plateCode)}/history-members`
      try {
        await apiGet(endpoint)
      } catch (err) {
        if (!disposed && generation === requestGeneration) {
          state.klineData = null
          state.klineError = extractErrMessage(err)
        }
      }
    } else {
      try {
        const count = period === '1m' ? 240 : 90
        const res = await apiGet(`/plates/${encodeURIComponent(plateCode)}/kline?period=${encodeURIComponent(period)}&count=${count}`)
        if (!disposed && generation === requestGeneration) state.klineData = res
      } catch (err) {
        if (!disposed && generation === requestGeneration) {
          state.klineData = null
          state.klineError = extractErrMessage(err)
        }
      }
    }

    try {
      const mRes = await apiGet(`/plates/${encodeURIComponent(plateCode)}/members?page_size=100`)
      if (!disposed && generation === requestGeneration) state.membersData = mRes
    } catch (err) {
      if (!disposed && generation === requestGeneration) {
        state.membersData = null
        state.membersError = extractErrMessage(err)
      }
    }

    if (!disposed && generation === requestGeneration) {
      state.loadingDetail = false
      render()
    }
  }

  async function loadAll() {
    if (disposed) return
    state.loadingCatalog = true
    state.pageError = ''
    render()
    try {
      const st = await apiGet('/status')
      if (disposed) return
      state.status = st
      if (!st.gateway_configured) {
        state.catalog = []
        state.pageError = '未配置 GXQuotes 网关地址（KLINE_API_BASE_URL 或 gxquotes_base_url），中焯概念当前不可用且不回退 TickFlow。'
        state.loadingCatalog = false
        render()
        return
      }
      const cat = await apiGet(`/catalog?sort_by=${encodeURIComponent(state.sortBy)}&direction=desc`)
      if (disposed) return
      state.catalogMeta = cat
      state.catalog = Array.isArray(cat.items) ? cat.items : []
      if (!state.selectedCode && state.catalog.length > 0) {
        state.selectedCode = state.catalog[0].plate_code
      }
      state.loadingCatalog = false
      render()
      if (state.selectedCode) {
        await loadDetail(state.selectedCode)
      }
    } catch (err) {
      if (!disposed) {
        state.loadingCatalog = false
        state.pageError = extractErrMessage(err)
        render()
      }
    }
  }

  async function runExtSync() {
    if (!ctx?.api?.extDataPullRun || state.syncingExt) return
    state.syncingExt = true
    state.syncNotice = '正在同步中焯概念当前成分至扩展表 ext_gn_gx…'
    render()
    try {
      const res = await ctx.api.extDataPullRun(EXT_CONFIG_ID)
      const st = await apiGet('/status')
      if (!disposed) {
        state.status = st
        state.syncNotice = `已同步至 ext_gn_gx：共 ${res?.rows ?? 0} 只股票（状态: ${res?.status ?? 'ok'}）`
      }
    } catch (err) {
      if (!disposed) {
        state.syncNotice = `同步失败：${extractErrMessage(err)}`
      }
    } finally {
      if (!disposed) {
        state.syncingExt = false
        render()
      }
    }
  }

  function render() {
    if (disposed) return
    root.innerHTML = ''

    // Header
    const header = el('div', {
      display: 'flex',
      flexWrap: 'wrap',
      justifyContent: 'space-between',
      alignItems: 'center',
      gap: '12px',
      marginBottom: '14px',
    })
    const titleBox = el('div')
    titleBox.appendChild(el('h1', { fontSize: '20px', fontWeight: '600', margin: '0' }, '中焯概念板块（GXQuotes）'))
    titleBox.appendChild(el('div', { fontSize: '12px', opacity: '0.75', marginTop: '4px' },
      '数据源：GXQuotes 板块协议（market=44） · 独立于同花顺概念 · 成分仅为查询时点当前成分（禁止用于历史回测）'))
    header.appendChild(titleBox)

    const actions = el('div', { display: 'flex', gap: '8px', alignItems: 'center' })
    const syncBtn = el('button', {
      height: '32px',
      padding: '0 12px',
      borderRadius: '8px',
      border: '1px solid rgba(59,130,246,0.45)',
      background: 'rgba(59,130,246,0.16)',
      color: 'inherit',
      fontSize: '12px',
      cursor: state.syncingExt ? 'wait' : 'pointer',
    }, state.syncingExt ? '同步中…' : '同步当前成分到扩展表 (ext_gn_gx)')
    syncBtn.disabled = state.syncingExt || !state.status?.gateway_configured
    syncBtn.onclick = () => { void runExtSync() }
    actions.appendChild(syncBtn)

    const refreshBtn = el('button', {
      height: '32px',
      padding: '0 12px',
      borderRadius: '8px',
      border: '1px solid rgba(148,163,184,0.3)',
      background: 'transparent',
      color: 'inherit',
      fontSize: '12px',
      cursor: 'pointer',
    }, '刷新目录')
    refreshBtn.onclick = () => { void loadAll() }
    actions.appendChild(refreshBtn)
    header.appendChild(actions)
    root.appendChild(header)

    // Boundary & THS isolation banner
    const banner = el('div', {
      padding: '10px 14px',
      borderRadius: '10px',
      border: '1px solid rgba(245,158,11,0.35)',
      background: 'rgba(245,158,11,0.08)',
      fontSize: '12px',
      lineHeight: '1.6',
      marginBottom: '14px',
    })
    const extInfo = state.status?.ext_table
    const thsWarning = state.status?.ths_isolation?.warning
    banner.textContent = [
      '能力边界：概念分时（Action=10001）未经网关实测核验，明确不可用；概念历史时点成分无上游数据，明确不可用。',
      extInfo?.last_run ? `本地 ext_gn_gx 最近同步：${extInfo.last_rows ?? 0} 只标的（${extInfo.last_status ?? '未知'}）。` : '本地 ext_gn_gx 尚未执行同步。',
      thsWarning || '同花顺概念预设 ext_gn_ths 自动拉取已停用，无静默回退 TickFlow。',
    ].join(' ')
    root.appendChild(banner)

    if (state.syncNotice) {
      root.appendChild(el('div', {
        padding: '8px 12px',
        borderRadius: '8px',
        background: 'rgba(59,130,246,0.12)',
        fontSize: '12px',
        marginBottom: '12px',
      }, state.syncNotice))
    }

    if (state.pageError) {
      root.appendChild(el('div', {
        padding: '18px',
        borderRadius: '12px',
        border: '1px solid rgba(239,68,68,0.45)',
        background: 'rgba(239,68,68,0.1)',
        fontSize: '13px',
      }, `概念入口不可用：${state.pageError}`))
      return
    }

    if (state.loadingCatalog) {
      root.appendChild(el('div', { padding: '32px', textAlign: 'center', fontSize: '13px', opacity: '0.75' }, '正在加载中焯概念目录…'))
      return
    }

    // Two-column layout
    const grid = el('div', {
      display: 'grid',
      gridTemplateColumns: '300px minmax(0, 1fr)',
      gap: '16px',
      alignItems: 'start',
    })

    // Left rail: search + catalog list
    const left = el('div', {
      border: '1px solid rgba(148,163,184,0.22)',
      borderRadius: '12px',
      padding: '10px',
      background: 'rgba(15,23,42,0.18)',
    })
    const searchInput = el('input', {
      width: '100%',
      boxSizing: 'border-box',
      height: '32px',
      padding: '0 10px',
      borderRadius: '8px',
      border: '1px solid rgba(148,163,184,0.3)',
      background: 'transparent',
      color: 'inherit',
      fontSize: '12px',
      marginBottom: '8px',
    })
    searchInput.placeholder = '搜索概念名称或 99xxxx 代码'
    searchInput.value = state.search
    searchInput.oninput = e => {
      state.search = e.target.value || ''
      renderListOnly(listWrap)
    }
    left.appendChild(searchInput)

    const listWrap = el('div', { maxHeight: '640px', overflowY: 'auto' })
    renderListOnly(listWrap)
    left.appendChild(listWrap)
    grid.appendChild(left)

    // Right detail panel
    const right = el('div', {
      border: '1px solid rgba(148,163,184,0.22)',
      borderRadius: '12px',
      padding: '16px',
      background: 'rgba(15,23,42,0.18)',
    })
    const selectedPlate = state.catalog.find(p => p.plate_code === state.selectedCode) || null
    if (!selectedPlate) {
      right.appendChild(el('div', { fontSize: '13px', opacity: '0.7' }, '暂无概念板块数据'))
    } else {
      const topRow = el('div', { display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', flexWrap: 'wrap', gap: '8px', marginBottom: '12px' })
      const nameGroup = el('div')
      nameGroup.appendChild(el('span', { fontSize: '18px', fontWeight: '600', marginRight: '8px' }, selectedPlate.name))
      nameGroup.appendChild(el('span', { fontSize: '12px', opacity: '0.7', fontFamily: 'monospace' }, `${selectedPlate.plate_code} · market=44`))
      topRow.appendChild(nameGroup)

      const quoteGroup = el('div', { fontSize: '12px', display: 'flex', gap: '12px' })
      const pctSpan = el('span', { color: toneColor(selectedPlate.change_pct), fontWeight: '600', fontFamily: 'monospace' },
        `${fmtNum(selectedPlate.last_price)} 点 (${fmtPct(selectedPlate.change_pct)})`)
      quoteGroup.appendChild(pctSpan)
      quoteGroup.appendChild(el('span', { opacity: '0.75' }, `成交额 ${fmtAmount(selectedPlate.amount)}`))
      quoteGroup.appendChild(el('span', { opacity: '0.75' },
        `涨/跌/平 ${selectedPlate.up_count ?? '—'}/${selectedPlate.down_count ?? '—'}/${selectedPlate.flat_count ?? '—'}`))
      topRow.appendChild(quoteGroup)
      right.appendChild(topRow)

      // Period selector including explicit unavailable tabs
      const tabBar = el('div', { display: 'flex', gap: '6px', marginBottom: '10px', flexWrap: 'wrap' })
      const tabs = [
        ['daily', '概念指数日 K'],
        ['1m', '概念指数 1 分钟 K'],
        ['trend', '概念分时（未核验·不可用）'],
        ['history_members', '历史成分（无数据·不可用）'],
      ]
      tabs.forEach(([key, label]) => {
        const active = state.klinePeriod === key
        const btn = el('button', {
          height: '28px',
          padding: '0 10px',
          borderRadius: '6px',
          border: active ? '1px solid rgba(59,130,246,0.6)' : '1px solid rgba(148,163,184,0.25)',
          background: active ? 'rgba(59,130,246,0.18)' : 'transparent',
          color: 'inherit',
          fontSize: '11px',
          cursor: 'pointer',
        }, label)
        btn.onclick = () => {
          state.klinePeriod = key
          void loadDetail(selectedPlate.plate_code)
        }
        tabBar.appendChild(btn)
      })
      right.appendChild(tabBar)

      if (state.klineError) {
        right.appendChild(el('div', {
          padding: '12px',
          borderRadius: '8px',
          border: '1px solid rgba(239,68,68,0.4)',
          background: 'rgba(239,68,68,0.09)',
          fontSize: '12px',
          marginBottom: '14px',
        }, `不可用提示：${state.klineError}`))
      } else if (state.loadingDetail) {
        right.appendChild(el('div', { padding: '20px', fontSize: '12px', opacity: '0.7' }, '正在加载指数行情…'))
      } else {
        right.appendChild(renderKlineSvg(state.klineData?.bars || [], state.klinePeriod))
      }

      // Constituents table
      const memHeader = el('div', {
        display: 'flex',
        justifyContent: 'space-between',
        alignItems: 'center',
        marginTop: '16px',
        marginBottom: '8px',
      })
      const mCount = state.membersData?.member_count ?? 0
      memHeader.appendChild(el('div', { fontSize: '14px', fontWeight: '600' }, `当前成分股（${mCount} 只，已剔除板块自身行）`))
      memHeader.appendChild(el('div', { fontSize: '11px', opacity: '0.7' },
        state.membersData?.observed_at ? `查询时间: ${state.membersData.observed_at} · 当前成分，非历史时点` : '当前成分'))
      right.appendChild(memHeader)

      if (state.membersError) {
        right.appendChild(el('div', {
          padding: '12px',
          borderRadius: '8px',
          border: '1px solid rgba(239,68,68,0.4)',
          background: 'rgba(239,68,68,0.09)',
          fontSize: '12px',
        }, `成分加载失败：${state.membersError}`))
      } else {
        const members = state.membersData?.members || []
        if (members.length === 0) {
          right.appendChild(el('div', { padding: '16px', fontSize: '12px', opacity: '0.7' }, '该概念板块当前无有效 A 股成分股（0 只）'))
        } else {
          const navList = members.map(m => ({ symbol: m.symbol, name: m.name || m.symbol }))
          const tableWrap = el('div', { maxHeight: '380px', overflowY: 'auto', border: '1px solid rgba(148,163,184,0.18)', borderRadius: '8px' })
          const table = el('table', { width: '100%', borderCollapse: 'collapse', fontSize: '12px' })
          const thead = el('thead')
          const hr = el('tr', { borderBottom: '1px solid rgba(148,163,184,0.2)', textAlign: 'left' })
          ;['证券代码', '名称', '最新价', '涨跌幅', '换手率', '成交额', '成交量(手)'].forEach(col => {
            hr.appendChild(el('th', { padding: '8px 10px', fontWeight: '500', opacity: '0.75' }, col))
          })
          thead.appendChild(hr)
          table.appendChild(thead)

          const tbody = el('tbody')
          members.forEach(m => {
            const tr = el('tr', {
              borderBottom: '1px solid rgba(148,163,184,0.1)',
              cursor: ctx?.ui?.openStockPreview ? 'pointer' : 'default',
            })
            tr.onclick = () => {
              ctx?.ui?.openStockPreview?.({ symbol: m.symbol, name: m.name || m.symbol, navList })
            }
            tr.appendChild(el('td', { padding: '7px 10px', fontFamily: 'monospace' }, m.symbol))
            tr.appendChild(el('td', { padding: '7px 10px' }, m.name || '—'))
            tr.appendChild(el('td', { padding: '7px 10px', fontFamily: 'monospace' }, fmtNum(m.last_price)))
            tr.appendChild(el('td', { padding: '7px 10px', fontFamily: 'monospace', color: toneColor(m.change_pct) }, fmtPct(m.change_pct)))
            tr.appendChild(el('td', { padding: '7px 10px', fontFamily: 'monospace' }, fmtPct(m.turnover_rate)))
            tr.appendChild(el('td', { padding: '7px 10px', fontFamily: 'monospace' }, fmtAmount(m.amount)))
            tr.appendChild(el('td', { padding: '7px 10px', fontFamily: 'monospace' }, m.volume_lots != null ? fmtNum(m.volume_lots, 0) : '—'))
            tbody.appendChild(tr)
          })
          table.appendChild(tbody)
          tableWrap.appendChild(table)
          right.appendChild(tableWrap)
        }
      }
    }

    grid.appendChild(right)
    root.appendChild(grid)
  }

  function renderListOnly(listWrap) {
    listWrap.innerHTML = ''
    const q = state.search.trim().toLowerCase()
    const filtered = q
      ? state.catalog.filter(p => p.name.toLowerCase().includes(q) || p.plate_code.toLowerCase().includes(q))
      : state.catalog

    if (filtered.length === 0) {
      listWrap.appendChild(el('div', { padding: '14px', fontSize: '12px', opacity: '0.7' }, '无匹配概念板块'))
      return
    }

    filtered.forEach(item => {
      const active = item.plate_code === state.selectedCode
      const row = el('button', {
        display: 'block',
        width: '100%',
        textAlign: 'left',
        padding: '8px 10px',
        marginBottom: '4px',
        borderRadius: '8px',
        border: active ? '1px solid rgba(59,130,246,0.55)' : '1px solid transparent',
        background: active ? 'rgba(59,130,246,0.14)' : 'transparent',
        color: 'inherit',
        cursor: 'pointer',
      })
      const line1 = el('div', { display: 'flex', justifyContent: 'space-between', fontSize: '12px', fontWeight: '500' })
      line1.appendChild(el('span', null, item.name))
      line1.appendChild(el('span', { fontFamily: 'monospace', color: toneColor(item.change_pct) }, fmtPct(item.change_pct)))
      row.appendChild(line1)

      const line2 = el('div', { display: 'flex', justifyContent: 'space-between', fontSize: '11px', opacity: '0.68', marginTop: '3px' })
      line2.appendChild(el('span', { fontFamily: 'monospace' }, item.plate_code))
      line2.appendChild(el('span', null, `${fmtNum(item.last_price)} 点 · 额 ${fmtAmount(item.amount)}`))
      row.appendChild(line2)

      row.onclick = () => {
        state.selectedCode = item.plate_code
        render()
        void loadDetail(item.plate_code)
      }
      listWrap.appendChild(row)
    })
  }

  void loadAll()
  return () => {
    disposed = true
    container.innerHTML = ''
  }
}

function mountStockPreviewConceptsTab(container, ctx, props) {
  let disposed = false

  async function renderForProps(currentProps) {
    if (disposed) return
    const symbol = String(currentProps?.symbol || '').trim().toUpperCase()
    container.innerHTML = ''
    const box = el('div', { padding: '14px 16px', fontSize: '12px', lineHeight: '1.6' })
    container.appendChild(box)
    if (!symbol) {
      box.textContent = '未指定证券代码'
      return
    }
    box.textContent = `正在读取 ${symbol} 的中焯概念归属（ext_gn_gx）…`
    try {
      const res = await ctx?.api?.extDataRows?.(EXT_CONFIG_ID, { filter: [`symbol:${symbol}`], limit: 1 })
      if (disposed) return
      box.innerHTML = ''
      const row = res?.rows?.[0]
      if (!row || !row['所属中焯概念']) {
        box.appendChild(el('div', { opacity: '0.8' },
          `本地 ext_gn_gx 暂无 ${symbol} 的中焯概念记录（请先在「中焯概念」页或「数据」页执行同步）。`))
        box.appendChild(el('div', { fontSize: '11px', opacity: '0.65', marginTop: '6px' },
          '说明：中焯概念与同花顺概念相互独立，仅记录最近一次查询时点的当前成分，不回退其他数据源。'))
        return
      }
      const concepts = String(row['所属中焯概念']).split(';').map(s => s.trim()).filter(Boolean)
      box.appendChild(el('div', { fontSize: '11px', opacity: '0.7', marginBottom: '8px' },
        `数据源：GXQuotes 中焯概念（ext_gn_gx） · 成分口径：当前成分（非历史时点） · 采集时间：${row['采集时间'] || res?.date || '未知'}`))
      const tags = el('div', { display: 'flex', flexWrap: 'wrap', gap: '6px' })
      concepts.forEach(c => {
        tags.appendChild(el('span', {
          padding: '3px 9px',
          borderRadius: '999px',
          border: '1px solid rgba(59,130,246,0.4)',
          background: 'rgba(59,130,246,0.12)',
          fontSize: '12px',
        }, c))
      })
      box.appendChild(tags)
    } catch (err) {
      if (disposed) return
      box.innerHTML = ''
      box.textContent = `读取中焯概念归属不可用：${extractErrMessage(err)}（请确认已安装扩展并在数据页同步 ext_gn_gx）`
    }
  }

  void renderForProps(props)
  return {
    update(nextProps) {
      void renderForProps(nextProps)
    },
    unmount() {
      disposed = true
      container.innerHTML = ''
    },
  }
}

const extension = {
  id: EXTENSION_ID,
  apiVersion: 1,
  routes: [
    {
      id: 'gxquotes-concepts',
      path: '/gxquotes-concepts',
      mount: mountConceptPage,
    },
  ],
  navigation: [
    {
      id: 'gxquotes-concepts',
      routeId: 'gxquotes-concepts',
      label: '中焯概念',
      icon: 'BarChart3',
    },
  ],
  slots: [
    {
      name: 'stock-preview.tabs',
      id: 'gxquotes-stock-concepts',
      label: '中焯概念',
      order: 120,
      mount: mountStockPreviewConceptsTab,
    },
  ],
}

export default extension
