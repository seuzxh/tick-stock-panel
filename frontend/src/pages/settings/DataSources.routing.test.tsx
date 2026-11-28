// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, test, vi } from 'vitest'
import { SettingsDataSourcesPanel } from './DataSources'

const { api, toast } = vi.hoisted(() => ({
  api: { dataSources: vi.fn(), capabilityMatrix: vi.fn(), updateDataProviders: vi.fn() },
  toast: vi.fn(),
}))
vi.mock('@/lib/api', () => ({ api }))
vi.mock('@/components/Toast', () => ({ toast }))
vi.mock('@/extensions/ExtensionSlot', () => ({ ExtensionSlot: () => null }))
vi.mock('@/lib/useSharedQueries', () => ({
  usePreferences: () => ({ data: {} }), useCapabilities: () => ({ data: undefined }),
}))
vi.mock('./Keys', () => ({
  TickFlowKeySection: () => null, TierHelpPopover: () => null, useInvalidateTierRelated: () => vi.fn(),
}))

test('apply requires confirmation, lists retained routes and submits only declared capabilities', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  api.dataSources.mockResolvedValue({ builtin: [], plugins: [{
    name: 'demo', display_name: '演示源', datasets: ['daily'], available: true,
  }], custom: [], errors: [] })
  api.capabilityMatrix.mockResolvedValue({ capabilities: [
    { id: 'daily', label: '日K', field: 'daily_data_provider', tf_tier: 'none', effective: 'old', effective_display: '原来源', candidates: [], pending: [], usable: false },
    { id: 'financial', label: '财务数据', field: 'financial_data_provider', tf_tier: 'expert', effective: 'missing', effective_display: '失效来源', candidates: [], pending: [], usable: false },
  ] })
  api.updateDataProviders.mockRejectedValueOnce(new Error('保存失败')).mockResolvedValueOnce({})
  const node = document.createElement('div')
  document.body.append(node)
  const root = createRoot(node)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const button = (text: string) => [...node.querySelectorAll('button')].find(b => b.textContent === text)!
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><SettingsDataSourcesPanel /></QueryClientProvider>))
    await vi.waitFor(() => expect(button('套用')).toBeTruthy())
    await act(async () => button('套用').click())
    expect(api.updateDataProviders).not.toHaveBeenCalled()
    expect(node.querySelector('[role="dialog"]')?.textContent).toContain('财务数据：保留 失效来源（不可用）')
    await act(async () => button('取消').click())
    expect(api.updateDataProviders).not.toHaveBeenCalled()
    await act(async () => button('套用').click())
    await act(async () => button('确认套用').click())
    await vi.waitFor(() => expect(node.querySelector('[role="alert"]')?.textContent).toBe('保存失败'))
    expect(api.updateDataProviders).toHaveBeenLastCalledWith({ daily_data_provider: 'demo' })
    await act(async () => button('确认套用').click())
    await vi.waitFor(() => expect(node.querySelector('[role="dialog"]')).toBeNull())
    expect(api.updateDataProviders).toHaveBeenCalledTimes(2)
  } finally {
    await act(async () => root.unmount())
    client.clear()
    node.remove()
  }
})
