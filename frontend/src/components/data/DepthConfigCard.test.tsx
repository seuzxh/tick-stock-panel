// @vitest-environment jsdom
import { renderToStaticMarkup } from 'react-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, it, vi } from 'vitest'
import { DepthConfigContent } from './DepthConfigCard'

const state = vi.hoisted(() => ({ usable: false }))
vi.mock('@/lib/useSharedQueries', () => ({
  usePreferences: () => ({ data: {} }),
  useCapabilities: () => ({ data: { capabilities: { 'depth5.batch': true } } }),
  useCapabilityMatrix: () => ({ data: { capabilities: [{ id: 'depth5', usable: state.usable }] } }),
}))
vi.mock('@/lib/capability-labels', () => ({ MissingCapChip: () => <span>配置数据源</span> }))

function render() {
  return renderToStaticMarkup(<QueryClientProvider client={new QueryClient()}>
    <DepthConfigContent />
  </QueryClientProvider>)
}

it('GXQuotes 未声明五档时，即使 TickFlow 有权限也显示不可用', () => {
  state.usable = false
  const html = render()
  expect(html).toContain('该数据当前不可用')
  expect(html).not.toContain('type="number"')
})

it('当前来源恢复五档能力后显示轮询配置', () => {
  state.usable = true
  const html = render()
  expect(html).toContain('轮询间隔')
  expect(html).toContain('type="number"')
})
