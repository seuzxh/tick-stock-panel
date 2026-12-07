// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { api } from './api'

vi.mock('@/components/Toast', () => ({ toast: vi.fn() }))

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('waits for the three-day server budget and receives the actual fallback date', async () => {
  vi.useFakeTimers()
  const fallback = { state: 'fallback_prev', trade_date: '2026-12-04', requested_date: '2026-12-07' }
  vi.stubGlobal('fetch', (_url: string, init: RequestInit) => new Promise<Response>((resolve, reject) => {
    const timer = setTimeout(() => resolve(new Response(JSON.stringify(fallback))), 90_050)
    init.signal!.addEventListener('abort', () => {
      clearTimeout(timer)
      reject(new DOMException('Aborted', 'AbortError'))
    })
  }))
  const result = api.dragonTiger('2026-12-07').then(value => ({ value }), error => ({ error }))
  await vi.advanceTimersByTimeAsync(90_050)
  expect(await result).toEqual({ value: fallback })
})

it('still aborts a stalled dragon tiger request after the bounded timeout', async () => {
  vi.useFakeTimers()
  vi.stubGlobal('fetch', (_url: string, init: RequestInit) => new Promise<Response>((_resolve, reject) => {
    init.signal!.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
  }))
  const result = api.dragonTiger().then(() => 'unexpected success', error => error.message)
  await vi.advanceTimersByTimeAsync(100_001)
  expect(await result).toContain('请求超时（100s）')
})
