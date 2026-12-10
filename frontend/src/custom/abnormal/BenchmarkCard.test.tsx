// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { AuctionView } from './Page'

const benchmark = vi.hoisted(() => vi.fn())
vi.mock('@/lib/api', () => ({ api: { auctionBenchmark: benchmark } }))
vi.mock('@/extensions/ExtensionSlot', () => ({
  ExtensionSlot: ({ name }: { name: string }) => <div aria-label={name} />,
}))

it('竞价页保留竞价插槽，不再请求旧名单或显示旧收益结论', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  const host = document.createElement('div')
  const root = createRoot(host)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  try {
    await act(async () => root.render(
      <QueryClientProvider client={client}><AuctionView onOpenStock={vi.fn()} /></QueryClientProvider>,
    ))
    expect(benchmark).not.toHaveBeenCalled()
    expect(host.querySelector('[aria-label="abnormal.auction.extra"]')).not.toBeNull()
    expect(host.textContent).not.toMatch(/同花顺|风向标|60 日回测|5~6|追高/)
  } finally {
    await act(async () => root.unmount())
    client.clear()
  }
})
