import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api, type AdjFactorEvent } from '@/lib/api'
import { cnToday } from '@/lib/kline'
import { QK } from '@/lib/queryKeys'

const fieldClass = 'mt-1 block w-full min-w-0 rounded-btn border border-border bg-base px-2 py-2 text-sm text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60'
const buttonClass = 'min-h-10 rounded-btn px-3 py-2 font-medium text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:opacity-40'

function amount(value: number | null, unit: string) {
  return value == null ? '—' : `${value} ${unit}`
}

function EventDetails({ event, estimate }: { event: AdjFactorEvent; estimate: boolean }) {
  const rights = event.kind === 'rights'
  const entitlement = event.entitlement
  const fields = [
    ['公告日', event.announcement_date], ['登记日', event.record_date],
    ...(rights ? [
      ['每股可配', amount(event.allot, '股')], ['配股价', amount(event.allot_price, '元/股')],
      ['缴款起始', event.payment_start], ['缴款截止', event.payment_end],
    ] : [
      ['每股派息（税前）', amount(event.dividend, '元')], ['每股送转', amount(event.bonus, '股')],
      ['派息日', event.pay_date], ['等差前收试算', amount(event.cash_adjusted_close, '元')],
    ]),
    ['上市日', event.listing_date], ['除权前收盘价', amount(event.prev_close, '元')],
  ]
  return (
    <article className="space-y-2 rounded-btn border border-border bg-base/50 p-3">
      <div className="flex flex-wrap items-center justify-between gap-1">
        <h4 className="font-medium text-foreground">{event.trade_date} · {rights ? '配股除权' : '除权除息'}</h4>
        <span className={event.matched ? 'text-accent' : 'text-secondary'}>{event.matched ? '已匹配本地因子' : '未匹配本地因子'}</span>
      </div>
      <p>{rights ? '配股年度' : '报告期'}：{event.period}</p>
      <dl className="grid grid-cols-2 gap-2 sm:grid-cols-4">
        {fields.map(([label, value]) => (
          <div key={label} className="min-w-0">
            <dt className="text-[11px]">{label}</dt>
            <dd className="break-words tabular-nums text-foreground">{value ?? '—'}</dd>
          </div>
        ))}
      </dl>
      {estimate && <p className="border-t border-border pt-2">
        {rights ? '配股不自动认购，未核实登记日时不试算。' : entitlement
          ? `模拟盘试算：登记日持有 ${amount(entitlement.quantity, '股')}，税前派息 ${amount(entitlement.cash, '元')}，送转 ${amount(entitlement.shares, '股')}`
          : '缺少计算依据，无法试算模拟盘权益。'}
      </p>}
    </article>
  )
}

export function AdjFactorDetailsPanel() {
  const qc = useQueryClient()
  const currentYear = Number(cnToday().slice(0, 4))
  const [symbol, setSymbol] = useState('')
  const [year, setYear] = useState(String(currentYear - 1))
  const [account, setAccount] = useState('')
  const accounts = useQuery({ queryKey: QK.paperAccounts, queryFn: api.paperAccounts })
  const query = useMutation({
    mutationFn: api.adjFactorDetails,
    retry: false,
    onSuccess: (_, input) => {
      if (!input.expected_revision) return
      void qc.invalidateQueries({ queryKey: QK.dataStatus })
      void qc.invalidateQueries({ queryKey: QK.tableSchema('adj_factor') })
    },
  })
  const code = symbol.trim().toUpperCase()
  const validSymbol = /^(?:(?:60|68)\d{4}\.SH|(?:00|30)\d{4}\.SZ)$/.test(code)
  const validYear = /^\d{4}$/.test(year) && Number(year) >= 2000 && Number(year) <= currentYear
  const candidates = accounts.data?.accounts ?? []
  const missingAccount = !!account && (accounts.isError || !candidates.some(a => a.id === account))
  const canSubmit = validSymbol && validYear && !missingAccount && !query.isPending
  const result = missingAccount ? undefined : query.data
  const applied = !!query.variables?.expected_revision
  const input = { symbol: code, year: Number(year), ...(account ? { account } : {}) }

  return (
    <section className="space-y-3 border-t border-border pt-3 text-xs leading-relaxed text-secondary">
      <h3 className="text-sm font-medium text-foreground">iFinD 分红送配</h3>
      <p>按报告年度查询已结束季度的分红送转及当年配股，除权日可能跨年。结果不是完整事件清单。查询和回填均消耗 iFinD 额度，模拟盘仅试算，不自动入账。</p>
      <form className="space-y-2" onSubmit={e => { e.preventDefault(); if (canSubmit) query.mutate(input) }}>
        <fieldset disabled={query.isPending} className="grid min-w-0 grid-cols-[minmax(0,1fr)_6rem] gap-2 sm:grid-cols-[1fr_6rem_1fr]">
          <label className="min-w-0">沪深 A 股代码
            <input type="text" value={symbol} placeholder="600519.SH" required autoComplete="off" spellCheck={false}
              className={`${fieldClass} font-mono`} onChange={e => { setSymbol(e.target.value); query.reset() }} />
          </label>
          <label>报告年度
            <input type="number" value={year} min={2000} max={currentYear} required className={fieldClass}
              onChange={e => { setYear(e.target.value); query.reset() }} />
          </label>
          <label className="col-span-2 min-w-0 sm:col-span-1">模拟盘账户（可选）
            <select value={account} className={fieldClass} disabled={!account && !candidates.length}
              onChange={e => { setAccount(e.target.value); query.reset() }}>
              <option value="">{accounts.isLoading ? '加载中…' : '不试算'}</option>
              {candidates.map(a => <option key={a.id} value={a.id}>{a.name || a.id}</option>)}
            </select>
          </label>
        </fieldset>
        {missingAccount && <p role="alert">账户不可用，请重新选择或取消试算。</p>}
        {accounts.isError && <p>账户加载失败，可不选账户查询。<button type="button" className="text-accent" onClick={() => void accounts.refetch()}>重新加载账户</button></p>}
        {code && !validSymbol && <p>请填写带交易所后缀的沪深 A 股代码，如 600519.SH、000001.SZ。</p>}
        {!validYear && <p>请输入 2000 至 {currentYear} 的四位年份。</p>}
        <button type="submit" disabled={!canSubmit} className={`${buttonClass} w-full border border-accent/30 bg-accent/5 hover:bg-accent/10`}>
          {query.isPending ? (applied ? '正在核对并回填…' : '正在查询…') : '查询预览'}
        </button>
      </form>
      {query.isError && <p role="alert" className="text-danger">{query.error.message}</p>}
      {result && <div className="space-y-2">
        <p role="status" className="text-foreground">{result.symbol} · {result.year} 年 · {applied ? `已回填 ${result.written} 条` : result.events.length ? `查到 ${result.events.length} 条` : '未查到已实施的分红送配'}</p>
        {result.events.map(event => <EventDetails key={`${event.kind}:${event.period}:${event.trade_date}`} event={event} estimate={!!account} />)}
        {!!result.events.length && <p>— 表示未提供或不适用。等差前收按单次实发金额试算，不是交易所参考价。</p>}
        {!applied && result.revision && <>
          <p>确认后将再次查询并消耗额度，仅回填已匹配的本地因子明细。</p>
          <button type="button" disabled={!canSubmit} className={`${buttonClass} w-full bg-accent/90 hover:bg-accent`}
            onClick={() => query.mutate({ ...input, expected_revision: result.revision! })}>核对并回填</button>
        </>}
      </div>}
    </section>
  )
}
