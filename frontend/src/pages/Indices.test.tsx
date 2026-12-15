// @vitest-environment jsdom
import { act, useState } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { Indices } from './Indices'

type MinuteResponse = {
  symbol: string
  date: string
  rows: { datetime: string; close: number }[]
}
const fixtures = vi.hoisted(() => ({
  pending: [] as { symbol: string; day: string; resolve: (value: MinuteResponse) => void }[],
  mounts: 0,
  quotesCalls: [] as (string[] | undefined)[],
  dailyCalls: [] as string[],
  minuteCalls: [] as string[],
}))

vi.mock('@/lib/api', () => ({
  api: {
    indexQuotes: async (symbols?: string[]) => {
      fixtures.quotesCalls.push(symbols)
      return { rows: [], count: 0 }
    },
    indexDaily: async (symbol: string) => ({
      ...(fixtures.dailyCalls.push(symbol), {}),
      symbol,
      rows: ['2026-09-09', '2026-09-10', '2026-09-11'].map(date => ({
        date, open: 10, high: 12, low: 9, close: 11, volume: 1,
      })),
    }),
    indexMinute: (symbol: string, day: string) => new Promise<MinuteResponse>(resolve => {
      fixtures.minuteCalls.push(symbol)
      fixtures.pending.push({ symbol, day, resolve })
    }),
  },
}))
vi.mock('@/lib/useSharedQueries', () => ({
  useCapabilities: () => ({ data: { capabilities: { 'kline.minute.batch': true } } }),
  useStyleIndices: () => ({ data: { rows: [], status: 'ok', message: null }, isLoading: false, isError: false }),
}))
vi.mock('@/components/charts/LightweightDaily', () => ({
  LightweightDaily: ({ data, onDateClick }: {
    data: { date: string }[]; onDateClick: (date: string) => void
  }) => <div>{data.map(row => (
    <button key={row.date} data-day={row.date} onClick={() => onDateClick(row.date)}>{row.date}</button>
  ))}</div>,
}))
vi.mock('@/components/charts/LightweightIntraday', () => ({
  LightweightIntraday: ({ data, date }: { data: MinuteResponse['rows']; date: string }) => {
    const [mount] = useState(() => ++fixtures.mounts)
    return <div data-chart data-mount={mount}>{`${date}|${data[0].datetime}|${data[0].close}`}</div>
  },
}))

let host: HTMLDivElement
let root: Root
let client: QueryClient

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  fixtures.pending.length = 0
  fixtures.mounts = 0
  fixtures.quotesCalls.length = 0
  fixtures.dailyCalls.length = 0
  fixtures.minuteCalls.length = 0
  localStorage.clear()
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
  client = new QueryClient({ defaultOptions: { queries: {
    retry: false, staleTime: Infinity, gcTime: Infinity,
  } } })
})

afterEach(async () => {
  await act(async () => root.unmount())
  client.clear()
  host.remove()
})

// React Query batches observer notifications on the next timer tick.
async function settle() {
  for (let i = 0; i < 5; i++) {
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  }
}

async function resolveDay(day: string, close: number) {
  const index = fixtures.pending.findIndex(call => call.day === day)
  expect(index).toBeGreaterThanOrEqual(0)
  const [call] = fixtures.pending.splice(index, 1)
  await act(async () => call.resolve({
    symbol: call.symbol, date: day, rows: [{ datetime: `${day}T09:35:00`, close }],
  }))
  await settle()
}

async function clickDay(day: string) {
  const button = host.querySelector<HTMLButtonElement>(`[data-day="${day}"]`)
  expect(button).not.toBeNull()
  await act(async () => button!.click())
  await settle()
}

it('keeps saved style IDs out of ordinary index quotes, daily K-lines and minute queries', async () => {
  localStorage.setItem('tsp-display-index-selection', JSON.stringify({
    v: 1, ids: ['gxquotes:style:993001', '399006.SZ'],
  }))
  await act(async () => root.render(
    <MemoryRouter initialEntries={['/indices?view=styles&symbol=gxquotes:style:growth']}>
      <QueryClientProvider client={client}><Indices /></QueryClientProvider>
    </MemoryRouter>,
  ))
  await settle()
  expect(fixtures.quotesCalls).toEqual([])
  expect(fixtures.dailyCalls).toEqual([])
  expect(fixtures.minuteCalls).toEqual([])
  expect(host.querySelector('[aria-label="全部 GXQuotes 风格"]')).not.toBeNull()
})

it('keeps all four core charts available after an empty display selection', async () => {
  localStorage.setItem('tsp-display-index-selection', JSON.stringify({ v: 1, ids: [] }))
  await act(async () => root.render(
    <MemoryRouter initialEntries={['/indices']}><QueryClientProvider client={client}><Indices /></QueryClientProvider></MemoryRouter>,
  ))
  await settle()
  expect(fixtures.quotesCalls).toEqual([['000001.SH', '399001.SZ', '399006.SZ', '000680.SH']])
  expect(fixtures.dailyCalls).toContain('000001.SH')
  expect(host.querySelectorAll('aside button')).toHaveLength(4)
  expect(host.querySelector('[aria-label="已选指数与风格"]')?.className).toContain('max-h-36')
  expect(host.querySelector('[aria-label="指数行情"]')).not.toBeNull()
})

it('opens the requested exchange index from a monitoring alert outside the core list', async () => {
  await act(async () => root.render(
    <MemoryRouter initialEntries={['/indices?symbol=000300.SH']}>
      <QueryClientProvider client={client}><Indices /></QueryClientProvider>
    </MemoryRouter>,
  ))
  await settle()
  expect(fixtures.dailyCalls).toEqual(['000300.SH'])
  expect(fixtures.minuteCalls).toEqual(['000300.SH'])
  expect(fixtures.quotesCalls[0]).toContain('000300.SH')
})

it('rejects a forged style ID in the core chart URL', async () => {
  localStorage.setItem('tsp-display-index-selection', JSON.stringify({ v: 1, ids: ['gxquotes:style:993001'] }))
  await act(async () => root.render(
    <MemoryRouter initialEntries={['/indices?symbol=gxquotes:style:993001']}>
      <QueryClientProvider client={client}><Indices /></QueryClientProvider>
    </MemoryRouter>,
  ))
  await settle()
  expect(fixtures.quotesCalls).toEqual([['000001.SH', '399001.SZ', '399006.SZ', '000680.SH']])
  expect(fixtures.dailyCalls).toEqual(['000001.SH'])
  expect(fixtures.dailyCalls).not.toContain('')
  expect(fixtures.minuteCalls).not.toContain('')
})

it('keeps selected dates isolated across delayed, out-of-order and cached responses', async () => {
  await act(async () => root.render(
    <MemoryRouter><QueryClientProvider client={client}><Indices /></QueryClientProvider></MemoryRouter>,
  ))
  await settle()
  const chart = () => host.querySelector<HTMLElement>('[data-chart]')
  await resolveDay('2026-09-11', 11)
  expect(chart()?.textContent).toBe('2026-09-11|2026-09-11T09:35:00|11')

  await clickDay('2026-09-10')
  expect(chart()).toBeNull()
  await clickDay('2026-09-09')
  await resolveDay('2026-09-10', 10)
  expect(chart()).toBeNull()
  await resolveDay('2026-09-09', 9)
  expect(chart()?.textContent).toBe('2026-09-09|2026-09-09T09:35:00|9')

  const mount9 = chart()?.dataset.mount
  await clickDay('2026-09-11')
  expect(chart()?.textContent).toBe('2026-09-11|2026-09-11T09:35:00|11')
  expect(chart()?.dataset.mount).not.toBe(mount9)

  const mount11 = chart()?.dataset.mount
  await act(async () => { void client.invalidateQueries({ queryKey: ['index-minute'] }) })
  await settle()
  expect(chart()?.textContent).toBe('2026-09-11|2026-09-11T09:35:00|11')
  await resolveDay('2026-09-11', 12)
  expect(chart()?.textContent).toBe('2026-09-11|2026-09-11T09:35:00|12')
  expect(chart()?.dataset.mount).toBe(mount11)
})
