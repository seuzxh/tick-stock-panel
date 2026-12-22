// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { DeliveryImport } from './Page'
import { deliveryApi, type DeliveryPreview } from '@/lib/api'

vi.mock('@/lib/api', () => ({
  deliveryApi: {
    accounts: vi.fn(), preview: vi.fn(), commit: vi.fn(), imports: vi.fn(),
    events: vi.fn(), ledger: vi.fn(), completeness: vi.fn(), createAccount: vi.fn(),
  },
}))

const preview: DeliveryPreview = {
  import_id: 'import-1', sheet_name: '交割单', format: 'xlsx', rows_total: 2,
  counts: { accepted: 1, duplicate: 0, suspected_duplicate: 0, review: 1, ignored: 0 },
  rows: [
    { import_id: 'import-1', source_row: 2, broker_event_id: 'A1', event_type: 'buy', raw_action: '证券买入', symbol: '000001', symbol_name: '平安银行', quantity: 100, quantity_unit: null, price: 10.5, amount: 1050, net_cash: -1055, fees: '{"total":5}', event_date: '2026-01-05', trade_time: null, review_status: 'accepted' },
    { import_id: 'import-1', source_row: 3, broker_event_id: 'A2', event_type: 'unknown', raw_action: '债券质押式回购', symbol: null, symbol_name: null, quantity: null, quantity_unit: null, price: null, amount: null, net_cash: null, fees: null, event_date: '2026-01-06', trade_time: null, review_status: 'review' },
  ],
}
let host: HTMLDivElement
let root: Root
let qc: QueryClient
beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.mocked(deliveryApi.accounts).mockResolvedValue({ accounts: [{ id: 'default', name: '默认账户', created_at: '', event_count: 0, first_date: null, last_date: null }] })
  vi.mocked(deliveryApi.imports).mockResolvedValue({ imports: [] })
  vi.mocked(deliveryApi.ledger).mockResolvedValue({ cash: 0, positions: {}, basis: '' })
  vi.mocked(deliveryApi.completeness).mockResolvedValue({ event_counts: {}, observed_range: null, has_opening_balance: false, unknown_fee_trades: 0, committed_imports: 0, metrics: { trade_facts: 'unavailable', buy_feature_profile: 'unavailable', realized_pnl: 'partial', account_return: 'partial', max_drawdown: 'partial' } })
  vi.mocked(deliveryApi.events).mockResolvedValue({
    events: [{ import_id: 'i1', source_row: 2, broker_event_id: 'A1', event_type: 'buy', raw_action: '证券买入', symbol: '000001', symbol_name: '平安银行', quantity: 100, quantity_unit: null, price: 10.5, amount: 1050, net_cash: -1055, fees: '{"total":5}', event_date: '2026-01-05', trade_time: null, review_status: 'accepted' }],
    total: 1,
  })
  vi.mocked(deliveryApi.createAccount).mockResolvedValue({ id: 'new', name: '副账户', created_at: '', event_count: 0, first_date: null, last_date: null })
  vi.mocked(deliveryApi.preview).mockResolvedValue(preview)
  vi.mocked(deliveryApi.commit).mockResolvedValue({ import_id: 'import-1', inserted: 1, duplicates_skipped: 0 })
  host = document.createElement('div'); document.body.append(host)
  root = createRoot(host)
  qc = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } })
})
afterEach(async () => { await act(async () => root.unmount()); qc.clear(); host.remove(); vi.clearAllMocks() })
async function flush() { await act(async () => { await new Promise(r => setTimeout(r, 20)) }) }
async function render() {
  await act(async () => root.render(<QueryClientProvider client={qc}><DeliveryImport /></QueryClientProvider>))
  await flush()
}
async function upload(file = new File(['x'], '交割单.xlsx')) {
  const input = document.querySelector('input[type=file]') as HTMLInputElement
  await act(async () => {
    Object.defineProperty(input, 'files', { value: [file] })
    input.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await flush()
}

it('shows the real-account context and empty state without fabricating analysis', async () => {
  await render()
  expect(host.textContent).toContain('个人交易')
  expect(host.textContent).toContain('选择 Excel 交割单')
  expect(host.textContent).toContain('交易事实记录')
  expect(host.textContent).not.toContain('0.00%')
})

it('blocks commit while review rows exist and shows their source rows', async () => {
  await render()
  await upload()
  expect(deliveryApi.preview).toHaveBeenCalled()
  expect(host.textContent).toContain('可入账 1')
  expect(host.textContent).toContain('待核对 1')
  expect(host.textContent).toContain('债券质押式回购')
  expect(host.textContent).toContain('整批暂不入账')
  const commit = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('确认入账')) as HTMLButtonElement
  expect(commit.disabled).toBe(true)
})

it('commits only after confirmation and reports inserted count', async () => {
  const clean: DeliveryPreview = { ...preview, counts: { ...preview.counts, review: 0, accepted: 2 }, rows: [preview.rows[0], { ...preview.rows[1], event_type: 'sell', review_status: 'accepted' }] }
  vi.mocked(deliveryApi.preview).mockResolvedValue(clean)
  await render()
  await upload()
  const commit = [...host.querySelectorAll('button')].find(b => b.textContent?.includes('确认入账')) as HTMLButtonElement
  expect(commit.disabled).toBe(false)
  await act(async () => commit.click())
  for (let i = 0; i < 10 && !host.textContent?.includes('已保存真实记录'); i++) await flush()
  expect(deliveryApi.commit).toHaveBeenCalledWith('import-1')
  expect(host.textContent).toContain('已保存真实记录')
  expect(host.textContent).toContain('新增 1 条')
})

it('asks for a sheet before previewing a multi-sheet workbook', async () => {
  vi.mocked(deliveryApi.preview).mockResolvedValueOnce({ sheets: ['说明', '真实成交'] })
  await render()
  await upload()
  const select = host.querySelector<HTMLSelectElement>('select[aria-label="工作表"]')!
  expect(select).toBeTruthy()
  await act(async () => {
    select.value = '真实成交'
    select.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await flush()
  expect(deliveryApi.preview).toHaveBeenLastCalledWith(expect.any(File), 'default', '真实成交')
  expect(host.textContent).toContain('待核对 1')
})

it('requires explicit review before keeping a suspected fill', async () => {
  vi.mocked(deliveryApi.preview).mockResolvedValueOnce({
    ...preview, counts: { ...preview.counts, review: 0, suspected_duplicate: 1 },
    rows: [preview.rows[0], { ...preview.rows[0], source_row: 3, review_status: 'suspected_duplicate' }],
  })
  await render()
  await upload()
  const button = [...host.querySelectorAll('button')].find(item => item.textContent?.includes('确认入账'))!
  expect(button.disabled).toBe(true)
  const select = host.querySelector<HTMLSelectElement>('select[aria-label="核对第 3 行"]')!
  await act(async () => {
    select.value = 'keep'
    select.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await act(async () => button.click())
  await flush()
  expect(deliveryApi.commit).toHaveBeenCalledWith('import-1', { 3: 'keep' })
})

it('surfaces upload errors without a fake success state', async () => {
  vi.mocked(deliveryApi.preview).mockRejectedValue(new Error('缺少必需表头：成交日期'))
  await render()
  await upload()
  expect(host.querySelector('[role=alert]')?.textContent).toContain('缺少必需表头')
  expect(host.textContent).not.toContain('已保存真实记录')
})

it('creates an account and lists committed events', async () => {
  await render()
  expect(host.textContent).toContain('已入账记录')
  expect(host.textContent).toContain('平安银行')
  await act(async () => {
    ;[...host.querySelectorAll('button')].find(b => b.textContent?.includes('新建账户'))!.click()
  })
  await flush()
  expect(host.textContent).toContain('新建真实记录账户')
  const name = document.querySelector<HTMLInputElement>('#new-account-name')!
  expect(name).toBeTruthy()
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value')!.set!
    setter.call(name, '副账户')
    name.dispatchEvent(new Event('input', { bubbles: true }))
  })
  await act(async () => {
    const createBtn = [...host.querySelectorAll('button')].find(b => b.textContent?.trim() === '创建')
    expect(createBtn).toBeTruthy()
    expect((createBtn as HTMLButtonElement).disabled).toBe(false)
    createBtn!.click()
  })
  await flush()
  expect(deliveryApi.createAccount).toHaveBeenCalledWith('副账户')
  expect(host.textContent).not.toContain('新建真实记录账户')
})
