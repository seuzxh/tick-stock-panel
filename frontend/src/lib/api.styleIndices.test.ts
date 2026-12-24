// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest'
import { api } from './api'

vi.mock('@/components/Toast', () => ({ toast: vi.fn() }))

afterEach(() => vi.unstubAllGlobals())

it('uses the dedicated style endpoint and preserves its status and decimal ratio contract', async () => {
  const body = {
    rows: [{ board_id: 'growth', name: '成长', code: 'growth', change_pct: 0.0366, leader_symbol: null, leader_name: null }],
    status: 'stale', message: '缓存已过期',
  }
  const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => new Response(JSON.stringify(body), {
    status: 200, headers: { 'Content-Type': 'application/json' },
  }))
  vi.stubGlobal('fetch', fetchMock)
  await expect(api.styleIndices()).resolves.toEqual(body)
  expect(fetchMock).toHaveBeenCalledExactlyOnceWith('/api/intraday/style-indices', expect.any(Object))
  expect(fetchMock.mock.calls[0]?.[0]).not.toContain('gxquotes:style:')
})
