import { ArrowDownRight, ArrowUpRight, Settings2 } from 'lucide-react'
import { Link } from 'react-router-dom'
import type { CSSProperties } from 'react'
import type { IndexQuote } from '@/lib/api'
import { openStockPreview } from '@/extensions/stockPreview'
import {
  buildDisplayIndexItems,
  isStyleIndexId,
  useIndexDisplaySelection,
  type DisplayIndexItem,
} from '@/lib/indexDisplay'
import { useStyleIndices } from '@/lib/useSharedQueries'
import { cn } from '@/lib/cn'

function pctText(value: number | null) {
  return value == null || !Number.isFinite(value) ? '--' : `${value > 0 ? '+' : ''}${value.toFixed(2)}%`
}

function pointText(value: number | null) {
  return value == null || !Number.isFinite(value) ? '--' : value.toFixed(2)
}

function LeaderButton({ item }: { item: DisplayIndexItem }) {
  if (!item.leader) return <span className="truncate text-muted">领涨 --</span>
  return (
    <button
      type="button"
      className="min-w-0 truncate text-left text-secondary hover:text-accent"
      title={`查看领涨股 ${item.leader.name || item.leader.symbol}`}
      onClick={() => openStockPreview({ symbol: item.leader!.symbol, name: item.leader!.name })}
    >
      领涨 {item.leader.name || item.leader.symbol}
    </button>
  )
}

function SidebarItem({ item }: { item: DisplayIndexItem }) {
  const color = item.changePct == null ? 'tsp-sidebar-note' : item.changePct > 0 ? 'tsp-sidebar-rise' : item.changePct < 0 ? 'tsp-sidebar-fall' : 'text-foreground'
  const content = (
    <>
      <span className="truncate text-secondary">{item.name}</span>
      <span className={cn('truncate text-right font-mono text-[10px] tabular-nums', color)}>{pctText(item.changePct)}</span>
    </>
  )
  return item.kind === 'core' ? (
    <Link to={`/indices?symbol=${encodeURIComponent(item.id)}`} className="tsp-sidebar-index" title={`${item.name} ${item.id}`}>
      {content}
    </Link>
  ) : (
    <Link to={`/indices?view=styles&symbol=${encodeURIComponent(item.id)}`} className="tsp-sidebar-index" title={`${item.name} · 风格指数，无点位`}>
      {content}
    </Link>
  )
}

function DashboardItem({ item, page }: { item: DisplayIndexItem; page: boolean }) {
  const color = item.changePct == null ? 'text-muted' : item.changePct > 0 ? 'text-bull' : item.changePct < 0 ? 'text-bear' : 'text-muted'
  const header = (
    <>
      <span className="truncate text-xs font-medium text-foreground">{item.name}</span>
      <span className={cn('shrink-0 font-mono text-xs font-semibold', color)}>{pctText(item.changePct)}</span>
    </>
  )
  const detail = item.kind === 'core' ? (
    <>
      <span className="truncate font-mono text-[10px] text-muted">{item.code}</span>
      <span className={cn('flex shrink-0 items-center gap-0.5 font-mono text-[11px]', color)}>
        {item.changePct != null && (item.changePct >= 0
          ? <ArrowUpRight className="h-3 w-3" aria-hidden="true" />
          : <ArrowDownRight className="h-3 w-3" aria-hidden="true" />)}
        {pointText(item.point)}
      </span>
    </>
  ) : (
    <>
      <span className="truncate font-mono text-[10px] text-muted">风格 · {item.code}</span>
      <span className="min-w-0 truncate text-right text-[10px]"><LeaderButton item={item} /></span>
    </>
  )
  const className = cn(
    'grid min-w-0 shrink-0 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-2 gap-y-1 rounded-lg border border-border bg-elevated/45 px-2 py-1.5',
    page ? 'w-full' : 'h-full w-full',
    item.kind === 'core' && 'hover:border-accent/40 hover:bg-elevated',
  )
  const widthStyle: CSSProperties | undefined = page ? undefined : {
    flex: '1 0 9rem', maxWidth: '18rem', minWidth: '0',
  }
  return (
    <div data-index-card data-index-kind={item.kind} style={widthStyle} className={cn(page ? 'min-w-0' : 'h-full')}>
      {item.kind === 'core' ? (
        <Link to={`/indices?symbol=${encodeURIComponent(item.id)}`} className={className} title={`查看 ${item.name} 行情`}>
          {header}{detail}
        </Link>
      ) : (
        <div className={className} title={item.quoteUnavailable ? `${item.name}：暂无风格行情` : `${item.name} · 风格指数，无点位`}>
          {header}{detail}
        </div>
      )}
    </div>
  )
}

export function SelectedIndexList({
  coreRows,
  historical = false,
  onManage,
  variant = 'dashboard',
  className,
  compact = false,
  showBrowse = true,
}: {
  coreRows: readonly IndexQuote[]
  /** 历史看板仅展示接口自身的核心指数，不混入实时风格或本地风格选择。 */
  historical?: boolean
  onManage: () => void
  variant?: 'dashboard' | 'sidebar' | 'page'
  className?: string
  compact?: boolean
  showBrowse?: boolean
}) {
  const { selectedIds } = useIndexDisplaySelection()
  const hasStyleSelection = selectedIds.some(isStyleIndexId)
  const styles = useStyleIndices(hasStyleSelection && !historical)
  const items = buildDisplayIndexItems(selectedIds, coreRows, styles.data?.rows ?? [])
  const visibleItems = historical ? items.filter(item => item.kind === 'core') : items
  const statusMessage = styles.isLoading && !styles.data
    ? '风格行情加载中…'
    : styles.isError && !styles.data
      ? '风格行情加载失败，仍可管理展示分类。'
      : styles.data?.status === 'stale'
        ? `风格数据已过期${styles.data.message ? `：${styles.data.message}` : ''}`
        : styles.data?.status === 'unsupported' || styles.data?.status === 'error'
          ? styles.data.message || '风格行情当前不可用'
          : null

  if (variant === 'sidebar') {
    return (
      <div className="tsp-sidebar-indices">
        <div className="mb-1 flex items-center justify-between px-1">
          <span className="tsp-sidebar-note text-[10px]">{selectedIds.length ? `展示 ${selectedIds.length} 项` : '未选择展示指数'}</span>
          <button type="button" onClick={onManage} aria-label="管理指数与风格" title="管理指数与风格" className="tsp-sidebar-icon-button h-6 min-h-6 w-6">
            <Settings2 className="h-3 w-3" aria-hidden="true" />
          </button>
        </div>
        <div className="tsp-sidebar-index-scroll" role="group" aria-label="已选指数与风格">
          {visibleItems.map(item => <SidebarItem key={item.id} item={item} />)}
          {selectedIds.length === 0 && (
            <button type="button" onClick={onManage} className="tsp-sidebar-note w-full px-1 py-2 text-left text-[11px] hover:text-foreground">
              打开管理，选择核心指数或风格
            </button>
          )}
        </div>
        {hasStyleSelection && statusMessage && <div role="status" className="tsp-sidebar-note px-1 pt-1 text-[10px] leading-4">{statusMessage}</div>}
      </div>
    )
  }

  const page = variant === 'page'
  return (
    <div className={cn('flex min-h-0 min-w-0 flex-col', page ? 'gap-2' : 'relative h-full overflow-hidden', className)}>
      <div className="flex shrink-0 items-center justify-between gap-2">
        {historical ? (
          <span className="truncate text-[10px] text-muted">{hasStyleSelection ? '历史日期不显示实时风格' : '历史核心指数'}</span>
        ) : hasStyleSelection && statusMessage ? (
          <span role="status" title={statusMessage} className="truncate text-[10px] text-warning">{statusMessage}</span>
        ) : (
          <span className="truncate text-[10px] text-muted">{selectedIds.length ? `指数与风格 · ${selectedIds.length} 项` : '未选择展示指数'}</span>
        )}
        <div className="flex shrink-0 items-center gap-2">
          {showBrowse && <Link to="/indices?view=styles" className="text-[10px] text-secondary hover:text-accent">浏览风格</Link>}
          <button type="button" onClick={onManage} aria-label="管理指数与风格" className="inline-flex h-6 items-center gap-1 rounded-btn border border-border px-1.5 text-[10px] text-secondary hover:bg-elevated hover:text-foreground">
            <Settings2 className="h-3 w-3" aria-hidden="true" />管理
          </button>
        </div>
      </div>
      {visibleItems.length === 0 ? (
        <button type="button" onClick={onManage} className="grid min-h-10 flex-1 place-items-center rounded-lg border border-dashed border-border px-3 text-center text-xs text-muted hover:text-foreground">
          {historical ? '未选择核心指数，点击管理' : '未选择展示指数，点击管理'}
        </button>
      ) : (
        <div
          data-index-scroll
          data-status={statusMessage ? 'message' : 'ok'}
          className={cn(
            'min-h-0 min-w-0',
            page ? 'grid grid-cols-1 gap-2 sm:grid-cols-2 xl:grid-cols-4' : 'absolute inset-x-0 bottom-0 top-7 flex gap-1 overflow-x-auto overflow-y-hidden pb-0.5',
            compact && 'max-h-24 overflow-y-auto',
          )}
        >
          {visibleItems.map(item => <DashboardItem key={item.id} item={item} page={page} />)}
        </div>
      )}
    </div>
  )
}
