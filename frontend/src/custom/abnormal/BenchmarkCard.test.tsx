// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import type { UseQueryResult } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import type { AuctionBenchmarkPayload } from '@/lib/api'
import { BenchmarkCard } from './Page'

it.each([undefined, 'GXQuotes 竞价基准能力未核验，当前不可用。'])(
  '竞价基准不可用时展示缺口，不引导启用旧源 (%s)', async message => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const host = document.createElement('div')
    const root = createRoot(host)
    const q = {
      data: { state: 'source_unavailable', message }, isLoading: false,
    } as UseQueryResult<AuctionBenchmarkPayload, Error>
    try {
      await act(async () => root.render(<BenchmarkCard q={q} onOpenStock={vi.fn()} />))
      expect(host.textContent).toContain('盘前风向标不可用')
      expect(host.textContent).toContain('GXQuotes 竞价基准能力未核验')
      expect(host.textContent).not.toContain('fuyao')
      expect(host.textContent).not.toContain('配置数据源')
      expect(host.querySelector('a')).toBeNull()
    } finally {
      await act(async () => root.unmount())
    }
  },
)
