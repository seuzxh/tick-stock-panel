import { ArrowDownRight, ArrowUpRight, Search, Settings2 } from 'lucide-react'
import { openStockPreview } from '@/extensions/stockPreview'
import type { StyleIndicesResponse } from '@/lib/api'
import { isStyleIndexId, useIndexDisplaySelection } from '@/lib/indexDisplay'
import { useStyleIndices } from '@/lib/useSharedQueries'
import { cn } from '@/lib/cn'

function statusOf(query: { data?: StyleIndicesResponse; isError: boolean; isLoading: boolean }) {
  if (query.isLoading && !query.data) return { tone: 'text-muted', text: '风格行情加载中…' }
  if (query.isError && !query.data) return { tone: 'text-danger', text: '风格行情加载失败，请稍后重试。' }
  if (!query.data || query.data.status === 'ok') return null
  if (query.data.status === 'stale') return { tone: 'text-warning', text: `数据已过期${query.data.message ? `：${query.data.message}` : ''}` }
  return { tone: 'text-muted', text: query.data.message || '风格行情当前不可用' }
}

export function StyleIndexBrowser({ search, selectedCode, onManage }: { search: string; selectedCode?: string; onManage: (boardId: string) => void }) {
  const styles = useStyleIndices(true)
  const { selectedIds } = useIndexDisplaySelection()
  const query = search.trim().toLocaleLowerCase()
  const rows = (styles.data?.rows ?? []).filter(row =>
    `${row.name} ${row.code} ${row.leader_name ?? ''} ${row.leader_symbol ?? ''}`.toLocaleLowerCase().includes(query),
  )
  const status = statusOf(styles)

  return (
    <section aria-label="全部 GXQuotes 风格" className="flex min-h-0 min-w-0 flex-col rounded-card border border-border bg-surface p-3">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="text-sm font-semibold text-foreground">GXQuotes 风格</h2>
          <p className="mt-1 text-xs text-muted">浏览全部风格及领涨股 · 风格无点位、无K线，不进入普通指数行情接口</p>
        </div>
        <button type="button" onClick={() => onManage('')} className="inline-flex h-8 items-center gap-1.5 rounded-btn border border-border px-2.5 text-xs text-secondary hover:bg-elevated hover:text-foreground">
          <Settings2 className="h-3.5 w-3.5" aria-hidden="true" />管理展示
        </button>
      </div>
      {status && <div role="status" className={cn('mb-2 rounded-btn bg-elevated/60 px-2.5 py-2 text-xs', status.tone)}>{status.text}</div>}
      {!styles.isLoading && !styles.isError && rows.length === 0 && (
        <div className="grid min-h-32 place-items-center rounded-card bg-elevated/40 p-6 text-center text-sm text-muted">
          {query ? `没有匹配“${search.trim()}”的风格` : '暂无风格行情'}
        </div>
      )}
      <div className="grid min-h-0 grid-cols-1 content-start gap-2 overflow-y-auto pr-0.5 sm:grid-cols-2 xl:grid-cols-3">
        {rows.filter(row => isStyleIndexId(row.board_id)).map(row => {
          const pct = typeof row.change_pct === 'number' ? row.change_pct * 100 : null
          const selected = selectedIds.includes(row.board_id)
          return (
            <article id={`style-${row.code}`} key={row.board_id} className={cn('min-w-0 rounded-card border bg-elevated/35 p-3', selectedCode === row.code ? 'border-accent/50 ring-1 ring-accent/20' : 'border-border')}>
              <div className="flex min-w-0 items-start justify-between gap-3">
                <div className="min-w-0">
                  <h3 className="truncate text-sm font-medium text-foreground" title={row.name}>{row.name}</h3>
                  <div className="mt-0.5 truncate font-mono text-[10px] text-muted">{row.code}</div>
                </div>
                <span className={cn('inline-flex shrink-0 items-center gap-0.5 font-mono text-sm font-semibold', pct == null ? 'text-muted' : pct > 0 ? 'text-bull' : pct < 0 ? 'text-bear' : 'text-muted')}>
                  {pct != null && (pct >= 0 ? <ArrowUpRight className="h-3.5 w-3.5" aria-hidden="true" /> : <ArrowDownRight className="h-3.5 w-3.5" aria-hidden="true" />)}
                  {pct == null ? '--' : `${pct > 0 ? '+' : ''}${pct.toFixed(2)}%`}
                </span>
              </div>
              <div className="mt-3 flex min-w-0 items-center justify-between gap-2 border-t border-border/60 pt-2 text-xs">
                {row.leader_symbol ? (
                  <button
                    type="button"
                    onClick={() => openStockPreview({ symbol: row.leader_symbol!, name: row.leader_name })}
                    className="min-w-0 truncate text-left text-secondary hover:text-accent"
                    title={`查看领涨股 ${row.leader_name || row.leader_symbol}`}
                  >
                    领涨 {row.leader_name || row.leader_symbol}
                  </button>
                ) : <span className="text-muted">领涨 --</span>}
                <button
                  type="button"
                  onClick={() => onManage(row.board_id)}
                  aria-pressed={selected}
                  className={cn('shrink-0 text-[11px]', selected ? 'text-accent' : 'text-muted hover:text-foreground')}
                >
                  {selected ? '已展示' : '加入展示'}
                </button>
              </div>
            </article>
          )
        })}
      </div>
    </section>
  )
}

export function StyleSearchInput({ value, onChange }: { value: string; onChange: (value: string) => void }) {
  return (
    <label className="relative block w-full max-w-xs">
      <span className="sr-only">搜索风格</span>
      <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted" aria-hidden="true" />
      <input
        aria-label="搜索风格"
        value={value}
        onChange={event => onChange(event.target.value)}
        placeholder="搜索风格、代码或领涨股"
        className="h-8 w-full rounded-btn border border-border bg-base pl-8 pr-2 text-xs text-foreground outline-none placeholder:text-muted focus:border-accent"
      />
    </label>
  )
}
