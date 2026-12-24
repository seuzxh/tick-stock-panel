import { useMemo, useState } from 'react'
import { createPortal } from 'react-dom'
import { ArrowDown, ArrowUp, Loader2, RotateCcw, Search, X } from 'lucide-react'
import { Modal } from './Modal'
import type { StyleIndex } from '@/lib/api'
import {
  CORE_INDEXES,
  DEFAULT_DISPLAY_INDEX_IDS,
  isStyleIndexId,
  useIndexDisplaySelection,
} from '@/lib/indexDisplay'
import { useStyleIndices } from '@/lib/useSharedQueries'
import { cn } from '@/lib/cn'

interface Category {
  id: string
  name: string
  code: string
  description: string
}

function moveId(ids: string[], id: string, offset: number) {
  const from = ids.indexOf(id)
  const to = from + offset
  if (from < 0 || to < 0 || to >= ids.length) return ids
  const next = [...ids]
  const [moved] = next.splice(from, 1)
  next.splice(to, 0, moved)
  return next
}

export function IndexDisplayManager({ onClose, initialSelectedId }: { onClose: () => void; initialSelectedId?: string }) {
  const { selectedIds, saveDisplayIndexSelection } = useIndexDisplaySelection()
  const [draft, setDraft] = useState(() => initialSelectedId && isStyleIndexId(initialSelectedId) && !selectedIds.includes(initialSelectedId)
    ? [...selectedIds, initialSelectedId] : selectedIds)
  const [search, setSearch] = useState('')
  const [saveError, setSaveError] = useState('')
  const styles = useStyleIndices(true)

  const categories = useMemo<Category[]>(() => [
    ...CORE_INDEXES.map(item => ({ id: item.symbol, name: item.name, code: item.symbol, description: '核心指数 · 保留日K与分时图表' })),
    ...(styles.data?.rows ?? []).filter(row => isStyleIndexId(row.board_id)).map((row: StyleIndex) => ({
      id: row.board_id, name: row.name, code: row.code, description: 'GXQuotes 风格 · 无点位',
    })),
  ], [styles.data?.rows])
  const filtered = categories.filter(item =>
    `${item.name} ${item.code} ${item.description}`.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()),
  )
  const selectedCategories = draft.map(id => {
    const category = categories.find(item => item.id === id)
    return category ?? {
      id,
      name: isStyleIndexId(id) ? id.slice('gxquotes:style:'.length) : id,
      code: id,
      description: '当前行情清单中不可用，可取消勾选',
    }
  })

  const toggle = (id: string) => {
    setDraft(previous => previous.includes(id) ? previous.filter(item => item !== id) : [...previous, id])
  }
  const save = () => {
    const result = saveDisplayIndexSelection(draft)
    if (result instanceof Error) {
      setSaveError(result.message || '浏览器本地存储不可用')
      return
    }
    setSaveError('')
    onClose()
  }

  return createPortal(
    <Modal
      onClose={onClose}
      labelledBy="index-display-manager-title"
      panelClassName="flex max-h-[min(46rem,90dvh)] w-[calc(100vw-2rem)] max-w-3xl flex-col overflow-hidden rounded-card border border-border bg-surface shadow-xl"
    >
      <div className="flex shrink-0 items-start justify-between gap-3 border-b border-border px-4 py-3">
        <div>
          <h2 id="index-display-manager-title" className="text-sm font-semibold text-foreground">管理指数与风格</h2>
          <p className="mt-1 text-xs text-muted">侧栏与市场看板共用此选择。风格仅展示涨跌幅和领涨股，不提供点位与K线。</p>
        </div>
        <button type="button" onClick={onClose} aria-label="关闭指数管理" className="rounded-btn p-1.5 text-muted hover:bg-elevated hover:text-foreground">
          <X className="h-4 w-4" aria-hidden="true" />
        </button>
      </div>

      <div className="grid min-h-0 flex-1 grid-rows-[minmax(8rem,0.8fr)_minmax(12rem,1.2fr)] md:grid-cols-[minmax(0,0.8fr)_minmax(0,1.2fr)] md:grid-rows-1">
        <section className="flex min-h-0 flex-col border-b border-border md:border-b-0 md:border-r" aria-label="勾选顺序">
          <div className="shrink-0 px-4 pb-2 pt-3 text-xs font-medium text-secondary">已选 {draft.length} 项 · 勾选顺序</div>
          <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
            {selectedCategories.length === 0 ? (
              <div className="rounded-btn border border-dashed border-border p-4 text-center text-xs text-muted">空选将隐藏行情列表，管理入口始终保留。</div>
            ) : selectedCategories.map((item, index) => (
              <div key={item.id} className="flex min-w-0 items-center gap-1 border-b border-border/60 py-1.5 last:border-0">
                <span className="min-w-0 flex-1 truncate px-1 text-xs text-secondary">{item.name}</span>
                <button type="button" onClick={() => setDraft(previous => previous.filter(id => id !== item.id))} aria-label={`移除 ${item.name}`} className="rounded p-1 text-muted hover:bg-danger/10 hover:text-danger">
                  <X className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <button type="button" disabled={index === 0} onClick={() => setDraft(previous => moveId(previous, item.id, -1))} aria-label={`上移 ${item.name}`} className="rounded p-1 text-muted hover:bg-elevated hover:text-foreground disabled:opacity-30">
                  <ArrowUp className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
                <button type="button" disabled={index === selectedCategories.length - 1} onClick={() => setDraft(previous => moveId(previous, item.id, 1))} aria-label={`下移 ${item.name}`} className="rounded p-1 text-muted hover:bg-elevated hover:text-foreground disabled:opacity-30">
                  <ArrowDown className="h-3.5 w-3.5" aria-hidden="true" />
                </button>
              </div>
            ))}
          </div>
        </section>

        <section className="flex min-h-0 flex-col" aria-label="全部分类">
          <div className="shrink-0 space-y-2 px-4 pb-2 pt-3">
            <label className="relative block">
              <span className="sr-only">搜索分类</span>
              <Search className="pointer-events-none absolute left-2.5 top-2 h-3.5 w-3.5 text-muted" aria-hidden="true" />
              <input
                aria-label="搜索分类"
                value={search}
                onChange={event => setSearch(event.target.value)}
                placeholder="搜索名称或代码"
                className="h-8 w-full rounded-btn border border-border bg-base pl-8 pr-2 text-xs text-foreground outline-none placeholder:text-muted focus:border-accent"
              />
            </label>
            {styles.isLoading && !styles.data && <div role="status" className="flex items-center gap-1.5 text-xs text-muted"><Loader2 className="h-3 w-3 animate-spin" />风格分类加载中…</div>}
            {styles.isError && !styles.data && <div role="alert" className="text-xs text-danger">风格分类加载失败，核心指数仍可勾选。</div>}
            {styles.data && styles.data.status !== 'ok' && (
              <div role="status" className={cn('text-xs', styles.data.status === 'stale' ? 'text-warning' : 'text-muted')}>
                {styles.data.status === 'stale' ? '风格数据已过期' : '风格分类当前不可用'}{styles.data.message ? `：${styles.data.message}` : ''}
              </div>
            )}
          </div>
          <div className="min-h-0 flex-1 overflow-y-auto px-3 pb-3">
            {filtered.length === 0 && !styles.isLoading && (
              <div className="p-5 text-center text-xs text-muted">{search ? '没有匹配的分类' : '暂无可选风格分类'}</div>
            )}
            {filtered.map(item => (
              <label key={item.id} className="flex min-w-0 cursor-pointer items-start gap-2.5 rounded-btn px-2 py-2 hover:bg-elevated/70">
                <input
                  type="checkbox"
                  checked={draft.includes(item.id)}
                  onChange={() => toggle(item.id)}
                  aria-label={`选择 ${item.name}`}
                  className="mt-0.5 h-4 w-4 shrink-0 accent-[hsl(var(--accent))]"
                />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-xs font-medium text-foreground">{item.name}</span>
                  <span className="mt-0.5 block truncate font-mono text-[10px] text-muted">{item.code} · {item.description}</span>
                </span>
              </label>
            ))}
          </div>
        </section>
      </div>

      {saveError && <div role="alert" className="shrink-0 border-t border-danger/20 bg-danger/5 px-4 py-2 text-xs text-danger">保存失败：{saveError}。草稿已保留，请释放浏览器存储空间后重试。</div>}
      <div className="flex shrink-0 flex-wrap items-center justify-between gap-2 border-t border-border px-4 py-3">
        <button type="button" onClick={() => setDraft([...DEFAULT_DISPLAY_INDEX_IDS])} className="inline-flex h-8 items-center gap-1.5 rounded-btn px-2 text-xs text-secondary hover:bg-elevated hover:text-foreground">
          <RotateCcw className="h-3.5 w-3.5" aria-hidden="true" />恢复默认
        </button>
        <div className="flex items-center gap-2">
          <button type="button" onClick={onClose} className="h-8 rounded-btn border border-border px-3 text-xs text-secondary hover:bg-elevated">取消</button>
          <button type="button" onClick={save} className="h-8 rounded-btn bg-accent px-4 text-xs font-medium text-white hover:bg-accent/90">保存</button>
        </div>
      </div>
    </Modal>,
    document.body,
  )
}
