import { useRef, useState, type DragEvent } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { AlertTriangle, CheckCircle2, FileUp, Loader2, Plus, RefreshCw, XCircle } from 'lucide-react'
import { deliveryApi, type DeliveryCounts, type DeliveryEvent, type DeliveryPreview } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { cn } from '@/lib/cn'
import { PageHeader } from '@/components/PageHeader'
import { Modal } from '@/components/Modal'

type Decision = 'keep' | 'skip'
const PAGE_SIZE = 100
const STATUS_LABEL: Record<string, string> = {
  accepted: '可入账',
  duplicate: '重复（将跳过）',
  suspected_duplicate: '疑似重复（需核对）',
  review: '待核对',
}
const STATUS_CLASS: Record<string, string> = {
  accepted: 'bg-emerald-500/10 text-emerald-800 dark:text-emerald-300',
  duplicate: 'bg-elevated text-secondary',
  suspected_duplicate: 'bg-warning/10 text-amber-800 dark:text-amber-300',
  review: 'bg-danger/10 text-red-700 dark:text-red-300',
}
const METRIC_LABEL: Record<string, string> = {
  trade_facts: '交易事实记录',
  buy_feature_profile: '买入特征画像',
  realized_pnl: '已实现盈亏',
  account_return: '账户收益率',
  max_drawdown: '最大回撤',
}
const METRIC_STATE: Record<string, string> = { available: '可用', partial: '部分可用', unavailable: '不可计算' }
const TYPE_LABEL: Record<string, string> = {
  buy: '买入', sell: '卖出', dividend: '分红', interest: '利息', fee: '费用',
  deposit: '转入', withdrawal: '转出', subscription: '认购', registration: '登记',
  opening_balance: '期初', reversal: '冲正', cancellation: '撤单', unknown: '未知操作', invalid_date: '日期无法识别',
}

function StatusBadge({ status }: { status: string }) {
  return <span className={cn('inline-flex whitespace-nowrap rounded px-2 py-0.5 text-[11px] leading-5', STATUS_CLASS[status] ?? 'bg-elevated text-secondary')}>{STATUS_LABEL[status] ?? status}</span>
}

function CountBar({ counts }: { counts: DeliveryCounts }) {
  const total = Object.values(counts).reduce((a, b) => a + b, 0)
  if (total === 0) return null
  return (
    <div className="flex flex-wrap gap-4 text-xs">
      <span className="text-secondary">共 {total} 行</span>
      <span className="text-emerald-700 dark:text-emerald-300">可入账 {counts.accepted}</span>
      <span className="text-secondary">重复 {counts.duplicate}</span>
      <span className="text-amber-800 dark:text-amber-300">疑似重复 {counts.suspected_duplicate}</span>
      <span className="text-red-700 dark:text-red-300">待核对 {counts.review}</span>
    </div>
  )
}

export function DeliveryImport() {
  const qc = useQueryClient()
  const fileInput = useRef<HTMLInputElement>(null)
  const [accountId, setAccountId] = useState('default')
  const [dragging, setDragging] = useState(false)
  const [preview, setPreview] = useState<DeliveryPreview | null>(null)
  const [book, setBook] = useState<{ file: File; sheets: string[] } | null>(null)
  const [decisions, setDecisions] = useState<Record<number, Decision>>({})
  const [page, setPage] = useState(0)
  const [issuesOnly, setIssuesOnly] = useState(false)
  const [result, setResult] = useState<{ inserted: number; duplicates: number } | null>(null)
  const [error, setError] = useState('')
  const [showCreate, setShowCreate] = useState(false)
  const [newAccountName, setNewAccountName] = useState('')
  const [eventFilter, setEventFilter] = useState('')
  const [eventOffset, setEventOffset] = useState(0)

  const accountsQuery = useQuery({ queryKey: QK.deliveryAccounts, queryFn: deliveryApi.accounts })
  const importsQuery = useQuery({ queryKey: QK.deliveryImports(accountId), queryFn: () => deliveryApi.imports(accountId) })
  const ledgerQuery = useQuery({ queryKey: QK.deliveryLedger(accountId), queryFn: () => deliveryApi.ledger(accountId) })
  const completenessQuery = useQuery({ queryKey: QK.deliveryCompleteness(accountId), queryFn: () => deliveryApi.completeness(accountId) })
  const eventsQuery = useQuery({
    queryKey: QK.deliveryEvents(accountId, eventFilter),
    queryFn: () => deliveryApi.events(accountId, eventFilter || undefined, 100, eventOffset),
    placeholderData: (previous) => previous,
  })

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: QK.deliveryAll })
  }

  const upload = useMutation({
    mutationFn: ({ file, sheet }: { file: File; sheet?: string }) => deliveryApi.preview(file, accountId, sheet),
    onSuccess: (data, { file }) => {
      if ('sheets' in data) {
        setBook({ file, sheets: data.sheets })
        return
      }
      setBook(null)
      setPage(0)
      setIssuesOnly(false)
      setDecisions({})
      setPreview(data)
      setResult(null)
      setError('')
      invalidate()
    },
    onError: (e: Error) => { setError(e.message); setPreview(null) },
  })

  const commit = useMutation({
    mutationFn: () => preview!.counts.suspected_duplicate
      ? deliveryApi.commit(preview!.import_id, decisions)
      : deliveryApi.commit(preview!.import_id),
    onSuccess: (data) => {
      setError('')
      setResult({ inserted: data.inserted, duplicates: data.duplicates_skipped })
      setPreview(null)
      invalidate()
    },
    onError: (e: Error) => setError(e.message),
  })

  const createAccount = useMutation({
    mutationFn: (name: string) => deliveryApi.createAccount(name),
    onSuccess: () => {
      setShowCreate(false)
      setNewAccountName('')
      invalidate()
    },
    onError: (e: Error) => setError(e.message),
  })

  const onFile = (file: File | undefined) => {
    if (!file || upload.isPending || commit.isPending) return
    setBook(null)
    if (!/\.(xlsx|xls)$/i.test(file.name)) { setError('请选择 Excel 文件（.xlsx / .xls）'); return }
    setError('')
    upload.mutate({ file })
  }

  const onDrop = (e: DragEvent) => {
    e.preventDefault()
    setDragging(false)
    onFile(e.dataTransfer.files?.[0])
  }

  const switchAccount = (next: string) => {
    if (next === accountId) return
    setAccountId(next)
    setBook(null)
    setPreview(null)
    setResult(null)
    setError('')
    setEventOffset(0)
  }

  const metrics = completenessQuery.data?.metrics
  const remaining = (preview?.counts.suspected_duplicate ?? 0) - Object.keys(decisions).length
  const kept = Object.values(decisions).filter(value => value === 'keep').length
  const canCommit = !!preview && preview.counts.review === 0 && remaining === 0 && preview.rows_total > 0 && !commit.isPending
  const visible = preview?.rows.filter(row => !issuesOnly || ['suspected_duplicate', 'review'].includes(row.review_status)) ?? []

  return (
    <div className="flex h-full flex-col">
      <PageHeader title="个人交易" subtitle="导入券商交割单，核对后保存为真实记录；真实记录不会触发任何模拟或策略交易" />
      <div className="min-h-0 flex-1 overflow-y-auto px-5 py-4">
        <div className="mx-auto max-w-6xl space-y-4">
          {/* 账户条 */}
          <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border bg-surface px-4 py-3">
            <label className="text-xs text-secondary" htmlFor="delivery-account">真实记录账户</label>
            <select
              id="delivery-account"
              disabled={upload.isPending || commit.isPending}
              value={accountId}
              onChange={(e) => switchAccount(e.target.value)}
              className="h-8 rounded-input border border-border bg-base px-2 text-xs text-foreground focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
            >
              {(accountsQuery.data?.accounts ?? []).map((a) => (
                <option key={a.id} value={a.id}>{a.name}{a.event_count ? `（${a.event_count} 条）` : ''}</option>
              ))}
            </select>
            <button type="button" onClick={() => { setNewAccountName(''); setShowCreate(true) }}
              className="inline-flex h-8 items-center gap-1 rounded-btn border border-border bg-base px-2 text-xs text-secondary hover:bg-elevated">
              <Plus className="h-3.5 w-3.5" aria-hidden="true" />新建账户
            </button>
            <div className="ml-auto text-[11px] text-muted">
              真实记录与模拟盘账户分开保存 · 预览不会写入记录
            </div>
          </div>

          {showCreate && (
            <Modal onClose={() => setShowCreate(false)}>
              <div className="space-y-4">
                <h2 className="text-sm font-medium text-foreground">新建真实记录账户</h2>
                <div className="space-y-2 text-xs">
                  <label htmlFor="new-account-name">账户名称（真实记录与模拟盘账户分离）</label>
                  <input id="new-account-name" className="w-full rounded-input border border-border bg-base px-3 py-2"
                    value={newAccountName} maxLength={40} autoFocus
                    onChange={(e) => setNewAccountName(e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') createAccount.mutate(newAccountName.trim()) }} />
                  {createAccount.isError && <div className="text-danger">{error}</div>}
                </div>
                <div className="flex justify-end gap-2">
                  <button type="button" onClick={() => setShowCreate(false)}
                    className="inline-flex h-9 items-center rounded-btn border border-border bg-base px-3 text-xs text-secondary hover:bg-elevated">取消</button>
                  <button type="button" disabled={!newAccountName.trim() || createAccount.isPending}
                    onClick={() => createAccount.mutate(newAccountName.trim())}
                    className="inline-flex h-9 items-center rounded-btn bg-blue-600 px-3 text-xs font-medium text-white hover:bg-blue-700 disabled:opacity-45">
                    {createAccount.isPending ? '创建中…' : '创建'}
                  </button>
                </div>
              </div>
            </Modal>
          )}

          {/* 上传区 */}
          {book && <div className="flex flex-wrap items-center gap-3 text-sm">
            <label>选择工作表
              <select aria-label="工作表" className="ml-2 rounded-input border border-border bg-base p-2"
                disabled={upload.isPending} value="" onChange={event => {
                  setError('')
                  upload.mutate({ file: book.file, sheet: event.target.value })
                }}>
                <option value="" disabled>请选择</option>
                {book.sheets.map(sheet => <option key={sheet} value={sheet}>{sheet}</option>)}
              </select>
            </label>
            <button disabled={upload.isPending} onClick={() => { setBook(null); setError('') }}>重新选文件</button>
            {upload.isPending && <span role="status">正在读取…</span>}
          </div>}
          {!book && !preview && !result && (
            <section
              role="button"
              tabIndex={0}
              aria-label="选择或拖入 Excel 交割单"
              onClick={() => fileInput.current?.click()}
              onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); fileInput.current?.click() } }}
              onDragOver={(e) => { e.preventDefault(); setDragging(true) }}
              onDragLeave={() => setDragging(false)}
              onDrop={onDrop}
              className={cn(
                'flex cursor-pointer flex-col items-center justify-center gap-2 rounded-xl border border-dashed px-6 py-12 text-center transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent',
                dragging ? 'border-accent bg-accent/5' : 'border-border bg-surface hover:bg-elevated/50',
              )}
            >
              <FileUp className="h-6 w-6 text-muted" aria-hidden="true" />
              <div className="text-sm text-foreground">选择 Excel 交割单，或拖入此处</div>
              <div className="text-xs text-muted">支持真正的 .xlsx / .xls 工作簿；读取后先预览，确认后才会保存记录</div>
              {upload.isPending && <div className="flex items-center gap-2 text-xs text-accent"><Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />正在读取并核对…</div>}
            </section>
          )}
          <input
            ref={fileInput}
            type="file"
            accept=".xlsx,.xls"
            className="hidden"
            onChange={(e) => { onFile(e.target.files?.[0]); e.target.value = '' }}
          />

          {error && (
            <div role="alert" className="flex items-start gap-2 rounded-xl bg-danger/10 px-4 py-3 text-xs text-red-800 dark:text-red-200">
              <XCircle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
              <div className="min-w-0 break-words">{error}</div>
            </div>
          )}

          {/* 预览核对 */}
          {preview && (
            <section className="space-y-3" aria-label="导入预览">
              <div className="flex flex-wrap items-center gap-3 rounded-xl border border-border bg-surface px-4 py-3">
                <div className="min-w-0">
                  <div className="truncate text-sm text-foreground">{preview.format === 'xlsx' ? 'Excel 工作簿' : 'Excel 工作簿（旧格式）'} · 工作表 “{preview.sheet_name}”</div>
                  <div className="mt-1"><CountBar counts={preview.counts} /></div>
                </div>
                <div className="ml-auto flex flex-wrap gap-2">
                  <button type="button" disabled={commit.isPending} onClick={() => { setPreview(null); setError('') }} className="inline-flex h-9 items-center rounded-btn border border-border bg-base px-3 text-xs text-secondary hover:bg-elevated focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent">取消</button>
                  <button type="button" onClick={() => commit.mutate()} disabled={!canCommit} className="inline-flex h-9 items-center gap-1.5 rounded-btn bg-blue-600 px-3 text-xs font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-45 focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent">
                    {commit.isPending ? <Loader2 className="h-3.5 w-3.5 animate-spin" aria-hidden="true" /> : <CheckCircle2 className="h-3.5 w-3.5" aria-hidden="true" />}
                    确认入账 {preview.counts.accepted + kept} 条
                  </button>
                </div>
              </div>
              {preview.counts.review > 0 && (
                <div className="flex items-start gap-2 rounded-xl bg-warning/10 px-4 py-3 text-xs text-amber-800 dark:text-amber-200">
                  <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
                  <div>存在 {preview.counts.review} 行待核对（编号冲突、未知操作、字段或日期异常）。整批暂不入账，请核对来源后重新上传。</div>
                </div>
              )}
              {(preview.counts.review + preview.counts.suspected_duplicate > 0) && <div className="flex flex-wrap gap-3 text-xs">
                <label><input type="checkbox" checked={issuesOnly} onChange={event => {
                  setIssuesOnly(event.target.checked); setPage(0)
                }} /> 只看需核对行</label>
                {remaining > 0 && <span role="status">还有 {remaining} 条疑似重复，请逐行选择保留或跳过</span>}
              </div>}
              <div className="overflow-x-auto rounded-xl border border-border bg-surface">
                <table className="w-full min-w-[880px] text-xs">
                  <thead className="bg-elevated/60 text-left text-secondary">
                    <tr>
                      <th className="px-3 py-2 font-medium">来源行</th>
                      <th className="px-3 py-2 font-medium">日期</th>
                      <th className="px-3 py-2 font-medium">证券</th>
                      <th className="px-3 py-2 font-medium">操作</th>
                      <th className="px-3 py-2 font-medium text-right">数量</th>
                      <th className="px-3 py-2 font-medium text-right">价格</th>
                      <th className="px-3 py-2 font-medium text-right">金额</th>
                      <th className="px-3 py-2 font-medium text-right">费用</th>
                      <th className="px-3 py-2 font-medium text-right">净现金</th>
                      <th className="px-3 py-2 font-medium">状态</th>
                    </tr>
                  </thead>
                  <tbody>
                    {visible.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).map(row =>
                      <PreviewRow key={row.source_row} row={row} decision={decisions[row.source_row]}
                        disabled={commit.isPending} choose={choice => setDecisions(current => ({ ...current, [row.source_row]: choice }))} />)}
                  </tbody>
                </table>
                {visible.length > PAGE_SIZE && (
                  <div className="flex gap-4 border-t border-border px-3 py-2 text-xs">
                    <button disabled={!page} onClick={() => setPage(page - 1)}>上一页</button>
                    第 {page + 1} / {Math.ceil(visible.length / PAGE_SIZE)} 页 · 确认范围为整批
                    <button disabled={(page + 1) * PAGE_SIZE >= visible.length} onClick={() => setPage(page + 1)}>下一页</button>
                  </div>
                )}
              </div>
            </section>
          )}

          {/* 结果 */}
          {result && (
            <section className="space-y-3 rounded-xl border border-emerald-500/30 bg-emerald-500/5 px-4 py-4" aria-live="polite">
              <div className="flex items-center gap-2 text-sm text-emerald-800 dark:text-emerald-200">
                <CheckCircle2 className="h-4 w-4" aria-hidden="true" />已保存真实记录
              </div>
              <div className="text-xs text-secondary">新增 {result.inserted} 条，跳过重复 {result.duplicates} 条。</div>
              <button type="button" onClick={() => setResult(null)} className="inline-flex h-9 items-center rounded-btn border border-border bg-base px-3 text-xs text-secondary hover:bg-elevated focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent">继续导入</button>
            </section>
          )}

          {/* 完整性与记录 */}
          <section className="grid gap-4 lg:grid-cols-[1fr_2fr]">
            <div className="space-y-3 rounded-xl border border-border bg-surface p-4">
              <div className="flex items-center justify-between">
                <h3 className="text-sm text-foreground">可分析范围</h3>
                <button type="button" onClick={() => invalidate()} aria-label="刷新" className="rounded-btn p-1 text-muted hover:bg-elevated focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"><RefreshCw className="h-3.5 w-3.5" aria-hidden="true" /></button>
              </div>
              {completenessQuery.data && (
                <>
                  <dl className="space-y-1.5 text-xs">
                    {Object.entries(METRIC_LABEL).map(([key, label]) => {
                      const state = metrics?.[key] ?? 'unavailable'
                      return (
                        <div key={key} className="flex items-center justify-between gap-2">
                          <dt className="text-secondary">{label}</dt>
                          <dd className={cn('font-mono', state === 'available' ? 'text-emerald-700 dark:text-emerald-300' : state === 'partial' ? 'text-amber-800 dark:text-amber-300' : 'text-muted')}>{METRIC_STATE[state]}</dd>
                        </div>
                      )
                    })}
                  </dl>
                  {completenessQuery.data.observed_range && (
                    <p className="text-[11px] leading-5 text-muted">已入账记录日期 {completenessQuery.data.observed_range.first_date} 至 {completenessQuery.data.observed_range.last_date}。该范围只说明观察到的记录，不证明区间完整。</p>
                  )}
                  {!completenessQuery.data.has_opening_balance && (
                    <p className="text-[11px] leading-5 text-muted">未导入期初余额或持仓成本，因此盈亏与账户收益率为部分可用或不可计算。</p>
                  )}
                </>
              )}
              {ledgerQuery.data && Object.keys(ledgerQuery.data.positions).length > 0 && (
                <div className="border-t border-border pt-3">
                  <div className="mb-1.5 text-xs text-secondary">已入账数量净变动（非实际持仓）</div>
                  <ul className="space-y-1 text-xs">
                    {Object.entries(ledgerQuery.data.positions).map(([symbol, p]) => (
                      <li key={symbol} className="flex justify-between gap-2"><span>{symbol} {p.name ?? ''}</span><span className="font-mono">{p.quantity}</span></li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            <div className="space-y-2 rounded-xl border border-border bg-surface p-4">
              <h3 className="text-sm text-foreground">导入批次</h3>
              {importsQuery.data?.imports.length === 0 && <p className="text-xs text-muted">尚无导入记录</p>}
              <ul className="divide-y divide-border text-xs">
                {(importsQuery.data?.imports ?? []).map((imp) => (
                  <li key={imp.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2">
                    <span className="min-w-0 flex-1 truncate text-foreground" title={imp.file_name}>{imp.file_name}</span>
                    <span className="text-secondary">可入账 {imp.accepted_rows} · 待核对 {imp.review_rows}</span>
                    <span className={cn('rounded px-2 py-0.5 text-[11px]', imp.status === 'committed' ? 'bg-emerald-500/10 text-emerald-800 dark:text-emerald-300' : 'bg-warning/10 text-amber-800 dark:text-amber-300')}>
                      {imp.status === 'committed' ? '已入账' : '预览（未入账）'}
                    </span>
                  </li>
                ))}
              </ul>
            </div>
          </section>

          <section className="space-y-2 rounded-xl border border-border bg-surface p-4">
            <div className="flex flex-wrap items-center gap-3">
              <h3 className="text-sm text-foreground">已入账记录</h3>
              <select aria-label="记录状态筛选" className="h-8 rounded-input border border-border bg-base px-2 text-xs"
                value={eventFilter} onChange={(e) => { setEventFilter(e.target.value); setEventOffset(0) }}>
                <option value="">全部状态</option>
                <option value="accepted">已入账</option>
                <option value="suspected_duplicate">疑似重复</option>
                <option value="review">待核对</option>
              </select>
              <span className="ml-auto text-[11px] text-muted">共 {eventsQuery.data?.total ?? 0} 条</span>
            </div>
            {eventsQuery.isLoading ? <p className="text-xs text-muted">加载中…</p>
              : eventsQuery.data?.events.length === 0 ? <p className="text-xs text-muted">暂无记录</p>
              : <div className="overflow-x-auto"><table className="w-full min-w-[760px] text-xs">
                <thead className="text-left text-secondary"><tr>
                  <th className="py-2 font-medium">日期</th><th className="py-2 font-medium">证券</th>
                  <th className="py-2 font-medium">操作</th><th className="py-2 text-right font-medium">数量</th>
                  <th className="py-2 text-right font-medium">价格</th><th className="py-2 text-right font-medium">净现金</th>
                  <th className="py-2 font-medium">编号</th></tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {(eventsQuery.data?.events ?? []).map((event) => (
                    <tr key={`${event.import_id}-${event.source_row}`} className="align-top">
                      <td className="py-1.5 pr-3 font-mono">{event.event_date || '—'}</td>
                      <td className="py-1.5 pr-3"><span className="font-mono">{event.symbol ?? '—'}</span>{event.symbol_name && <span className="ml-1 text-secondary">{event.symbol_name}</span>}</td>
                      <td className="py-1.5 pr-3 text-secondary">{event.raw_action}</td>
                      <td className="py-1.5 text-right font-mono">{event.quantity ?? '—'}</td>
                      <td className="py-1.5 text-right font-mono">{event.price ?? '—'}</td>
                      <td className="py-1.5 text-right font-mono">{event.net_cash ?? '—'}</td>
                      <td className="py-1.5 pl-3 font-mono text-muted">{event.broker_event_id ?? '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table></div>}
            {(eventsQuery.data?.total ?? 0) > 100 && (
              <div className="flex items-center gap-3 text-xs">
                <button disabled={!eventOffset} onClick={() => setEventOffset((current) => Math.max(0, current - 100))}>上一页</button>
                第 {Math.floor(eventOffset / 100) + 1} / {Math.ceil((eventsQuery.data?.total ?? 0) / 100)} 页
                <button disabled={eventOffset + 100 >= (eventsQuery.data?.total ?? 0)} onClick={() => setEventOffset((current) => current + 100)}>下一页</button>
              </div>
            )}
          </section>
        </div>
      </div>
    </div>
  )
}

function PreviewRow({ row, decision, choose, disabled }: {
  row: DeliveryEvent; decision?: Decision; choose: (choice: Decision) => void; disabled: boolean
}) {
  const fmt = (v: number | null) => v == null ? <span className="text-muted/60">—</span> : <span className="font-mono">{v}</span>
  return (
    <tr className="border-t border-border align-top">
      <td className="px-3 py-1.5 font-mono text-muted">{row.source_row}<div>{row.broker_event_id}</div></td>
      <td className="px-3 py-1.5 font-mono">{row.event_date || '—'}{row.trade_time && <span className="ml-1 text-muted">{row.trade_time}</span>}</td>
      <td className="px-3 py-1.5"><span className="font-mono">{row.symbol ?? '—'}</span>{row.symbol_name && <span className="ml-1 text-secondary">{row.symbol_name}</span>}</td>
      <td className="px-3 py-1.5"><span className="text-foreground">{row.raw_action || '—'}</span><span className="ml-1 text-muted">（{TYPE_LABEL[row.event_type] ?? row.event_type}）</span></td>
      <td className="px-3 py-1.5 text-right">{fmt(row.quantity)}</td>
      <td className="px-3 py-1.5 text-right">{fmt(row.price)}</td>
      <td className="px-3 py-1.5 text-right">{fmt(row.amount)}</td>
      <td className="px-3 py-1.5 text-right">{row.fees ? JSON.parse(row.fees).total : '—'}</td>
      <td className="px-3 py-1.5 text-right">{fmt(row.net_cash)}</td>
      <td className="px-3 py-1.5"><StatusBadge status={row.review_status} />
        {row.reason && <div className="min-w-40 text-danger">{row.reason}</div>}
        {row.previous && <div>原数量 {fmt(row.previous.quantity)} · 原价 {fmt(row.previous.price)} · 原金额 {fmt(row.previous.amount)} · 原费用 {row.previous.fees ? JSON.parse(row.previous.fees).total : '—'}</div>}
        {row.review_status === 'suspected_duplicate' && <select className="block rounded border border-border bg-base p-1"
          aria-label={`核对第 ${row.source_row} 行`} disabled={disabled} value={decision ?? ''}
          onChange={event => choose(event.target.value as Decision)}>
          <option disabled value="">请选择</option><option value="keep">保留独立成交</option><option value="skip">跳过重复</option>
        </select>}
      </td>
    </tr>
  )
}
