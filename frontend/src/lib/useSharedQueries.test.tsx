// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { api, type DataStatus } from './api'
import { useDataStatus, useStyleIndices, invalidateMarketQueries } from './useSharedQueries'
import { QK, SSE_INVALIDATE_PREFIXES } from './queryKeys'

vi.mock('./api', () => ({ api: { dataStatus: vi.fn(), styleIndices: vi.fn(), dataSources: vi.fn(), capabilityMatrix: vi.fn(), preferences: vi.fn(), capabilities: vi.fn(), quoteStatus: vi.fn() } }))

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.useFakeTimers()
  vi.clearAllMocks()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  client.clear()
  host.remove()
  vi.useRealTimers()
})

async function tick(ms: number) {
  await act(async () => { await vi.advanceTimersByTimeAsync(ms) })
}

async function mount(opts?: Parameters<typeof useDataStatus>[0]) {
  function Probe() {
    const { data } = useDataStatus(opts)
    return <output>{data?.enriched?.latest_date}</output>
  }
  await act(async () => root.render(
    <QueryClientProvider client={client}><Probe /></QueryClientProvider>,
  ))
  await tick(1)
}

it('cold snapshot is polled until statistics arrive, then polling stops', async () => {
  vi.mocked(api.dataStatus).mockResolvedValueOnce({ stats_pending: true } as DataStatus)
    .mockResolvedValue({ stats_pending: false, enriched: { latest_date: '2026-11-04' } } as DataStatus)
  await mount()
  expect(api.dataStatus).toHaveBeenCalledTimes(1)
  await tick(2_001)
  expect(host.textContent).toBe('2026-11-04')
  expect(api.dataStatus).toHaveBeenCalledTimes(2)
  await tick(60_000)
  expect(api.dataStatus).toHaveBeenCalledTimes(2)
})

it('polls style indices only while enabled and marks retained values stale on network failure', async () => {
  const row = { board_id: 'gxquotes:style:993001', name: '低价股', code: '993001', change_pct: 0.03196, leader_symbol: null, leader_name: null }
  vi.mocked(api.preferences).mockResolvedValue({ realtime_data_provider: 'gxquotes' } as Awaited<ReturnType<typeof api.preferences>>)
  vi.mocked(api.styleIndices).mockResolvedValueOnce({ rows: [row], status: 'ok', message: null }).mockRejectedValue(new Error('offline'))
  function Probe() {
    const query = useStyleIndices(true)
    return <output>{`${query.data?.status}:${query.data?.message ?? ''}:${query.data?.rows[0]?.name ?? ''}`}</output>
  }
  await act(async () => root.render(<QueryClientProvider client={client}><Probe /></QueryClientProvider>))
  await tick(1)
  expect(api.styleIndices).toHaveBeenCalledTimes(1)
  await tick(15_001)
  expect(api.styleIndices).toHaveBeenCalledTimes(2)
  expect(host.textContent).toBe('stale:网络刷新失败，展示上次成功快照:低价股')
  await act(async () => root.render(<QueryClientProvider client={client}><output /></QueryClientProvider>))
  const calls = vi.mocked(api.styleIndices).mock.calls.length
  await tick(30_000)
  expect(api.styleIndices).toHaveBeenCalledTimes(calls)
})

it('isolates style caches by provider and clears market snapshots on source changes', async () => {
  client.setQueryData(['style-indices', 'gxquotes'], { rows: [], status: 'ok' })
  client.setQueryData(['style-indices', 'other'], { rows: [], status: 'ok' })
  client.setQueryData(QK.indexQuotes, { rows: [{ symbol: '000001.SH' }] })
  const query = client.getQueryCache().find({ queryKey: ['style-indices', 'gxquotes'], exact: true })!
  query.setState({ status: 'pending', fetchStatus: 'fetching', data: undefined, dataUpdatedAt: 0, error: null, errorUpdatedAt: 0, fetchMeta: null, isInvalidated: false, fetchFailureCount: 0, fetchFailureReason: null, errorUpdateCount: 0 })
  await invalidateMarketQueries(client)
  expect(client.getQueryData(['style-indices', 'gxquotes'])).toBeUndefined()
  expect(client.getQueryData(['style-indices', 'other'])).toBeUndefined()
  expect(client.getQueryData(QK.indexQuotes)).toBeUndefined()
  expect(QK.styleIndices('gxquotes')).not.toEqual(QK.styleIndices('other'))
  expect(SSE_INVALIDATE_PREFIXES).not.toContain('style-indices')
})

it('an explicit polling opt-out is preserved', async () => {
  vi.mocked(api.dataStatus).mockResolvedValue({ stats_pending: true } as DataStatus)
  await mount({ refetchInterval: false })
  await tick(10_000)
  expect(api.dataStatus).toHaveBeenCalledTimes(1)
})
