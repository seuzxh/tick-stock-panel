// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type AdjFactorDetails } from '@/lib/api'
import { QK } from '@/lib/queryKeys'
import { AdjFactorSyncConfig } from './AdjFactorSyncConfig'

vi.mock('@/lib/api', () => ({ api: {
  pipelineAdjFactorRun: vi.fn(), adjFactorDetails: vi.fn(), paperAccounts: vi.fn(),
} }))

const preview: AdjFactorDetails = {
  symbol: '600519.SH', year: 2024, written: 0, revision: 'sample', events: [{
    period: '2024-12-31', kind: 'dividend', trade_date: '2025-06-26', announcement_date: '2025-06-20',
    record_date: '2025-06-25', pay_date: '2025-06-26', listing_date: null, payment_start: null, payment_end: null,
    dividend: 27.673, bonus: null, allot: null, allot_price: null, prev_close: 1435.86,
    cash_adjusted_close: 1408.19, matched: true, entitlement: { quantity: 0, cash: 0, shares: null },
  }],
}
let client: QueryClient
let root: Root
let host: HTMLDivElement
const onJobStart = vi.fn()
const button = (label: string) => [...host.querySelectorAll('button')].find(b => b.textContent === label)
const click = (label: string) => act(async () => { button(label)!.click() })
async function change(selector: string, value: string) {
  const el = host.querySelector<HTMLInputElement | HTMLSelectElement>(selector)!
  await act(async () => {
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value')!.set!.call(el, value)
    el.dispatchEvent(new Event(el.tagName === 'SELECT' ? 'change' : 'input', { bubbles: true }))
  })
}
async function render(hasCap = true, eventDetails = true) {
  await act(async () => root.render(<MemoryRouter><QueryClientProvider client={client}>
    <AdjFactorSyncConfig hasCap={hasCap} eventDetails={eventDetails} providerDisplay="iFinD" onJobStart={onJobStart} />
  </QueryClientProvider></MemoryRouter>))
}
async function fill() {
  await change('input[type=text]', '600519.sh')
  await change('input[type=number]', '2024')
}

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.resetAllMocks()
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  vi.mocked(api.paperAccounts).mockResolvedValue({ accounts: [{ id: 'test', name: '试算账户', status: 'active' }] })
  vi.mocked(api.adjFactorDetails).mockResolvedValue(preview)
})
afterEach(async () => {
  await act(async () => root.unmount())
  client.clear()
  host.remove()
})

it('未声明或不可用时不展示明细、不请求账户，仍使用原全历史任务', async () => {
  await render(false)
  expect(button('全历史同步除权因子')?.disabled).toBe(true)
  expect(button('查询预览')).toBeUndefined()
  await render(true, false)
  expect(button('查询预览')).toBeUndefined()
  expect(api.paperAccounts).not.toHaveBeenCalled()
  vi.mocked(api.pipelineAdjFactorRun).mockResolvedValue({ job_id: 'one', reused: false })
  await click('全历史同步除权因子')
  expect(onJobStart).toHaveBeenCalledWith('one')
})

it('按证券及报告年度试算，确认时才发送版本并刷新数据状态', async () => {
  await render()
  await fill()
  await vi.waitFor(() => expect(host.textContent).toContain('试算账户'))
  expect(host.querySelector('select')!.value).toBe('')
  await change('select', 'test')
  expect(api.adjFactorDetails).not.toHaveBeenCalled()
  await click('查询预览')
  await vi.waitFor(() => expect(button('核对并回填')).toBeDefined())
  const args = { symbol: '600519.SH', year: 2024, account: 'test' }
  expect(vi.mocked(api.adjFactorDetails).mock.calls[0][0]).toEqual(args)
  expect(host.textContent).toContain('27.673 元')
  expect(host.textContent).toContain('1408.19 元')
  expect(host.textContent).toContain('0 股')
  expect(host.textContent).toContain('0 元')
  expect(host.textContent).toContain('—')
  const invalidate = vi.spyOn(client, 'invalidateQueries')
  vi.mocked(api.adjFactorDetails).mockResolvedValue({ ...preview, written: 1 })
  await click('核对并回填')
  await vi.waitFor(() => expect(host.textContent).toContain('已回填 1 条'))
  expect(vi.mocked(api.adjFactorDetails).mock.calls[1][0]).toEqual({ ...args, expected_revision: 'sample' })
  expect(button('核对并回填')).toBeUndefined()
  expect(invalidate).toHaveBeenCalledWith({ queryKey: QK.dataStatus })
})

it('输入变化、切源和过期错误均清除旧预览；账户不是必填项', async () => {
  await render()
  expect(button('查询预览')?.disabled).toBe(true)
  await fill()
  await change('input[type=number]', '2999')
  expect(button('查询预览')?.disabled).toBe(true)
  await change('input[type=number]', '2024')
  for (const [selector, value] of [['input[type=text]', '000001.SZ'], ['input[type=number]', '2023'], ['select', 'test']]) {
    await fill()
    await click('查询预览')
    await vi.waitFor(() => expect(button('核对并回填')).toBeDefined())
    await change(selector, value)
    expect(button('核对并回填')).toBeUndefined()
    expect(host.textContent).not.toContain('27.673')
  }
  expect(vi.mocked(api.adjFactorDetails).mock.calls[0][0]).toEqual({ symbol: '600519.SH', year: 2024 })
  await click('查询预览')
  await vi.waitFor(() => expect(button('核对并回填')).toBeDefined())
  vi.mocked(api.adjFactorDetails).mockRejectedValueOnce(new Error('明细已变更，请重新查询'))
  await click('核对并回填')
  await vi.waitFor(() => expect(host.textContent).toContain('明细已变更'))
  expect(button('核对并回填')).toBeUndefined()
  expect(host.textContent).not.toContain('27.673')
  await click('查询预览')
  await vi.waitFor(() => expect(button('核对并回填')).toBeDefined())
  await render(true, false)
  await render()
  expect(button('核对并回填')).toBeUndefined()
})

it('未匹配的配股仅显示披露值和缴款日期，空结果不保留旧数据', async () => {
  vi.mocked(api.adjFactorDetails).mockResolvedValueOnce({ ...preview, revision: null, events: [{
    ...preview.events[0], kind: 'rights', period: '2024', pay_date: null, record_date: null,
    payment_start: '2024-01-19', payment_end: '2024-01-25', dividend: null, cash_adjusted_close: null,
    allot: 0.15, allot_price: 14.43, matched: false, entitlement: null,
  }] }).mockResolvedValueOnce({ ...preview, revision: null, events: [] })
  await render()
  await fill()
  await click('查询预览')
  await vi.waitFor(() => expect(host.textContent).toContain('14.43 元'))
  expect(host.textContent).toContain('2024-01-19')
  expect(host.textContent).toContain('2024-01-25')
  expect(host.textContent).toContain('未匹配')
  expect(button('核对并回填')).toBeUndefined()
  await click('查询预览')
  await vi.waitFor(() => expect(host.textContent).toContain('未查到'))
  expect(host.textContent).not.toContain('14.43 元')
})
