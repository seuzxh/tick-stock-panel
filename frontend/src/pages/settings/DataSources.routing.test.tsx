// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, test, vi } from 'vitest'
import { SettingsDataSourcesPanel } from './DataSources'

const { api, toast } = vi.hoisted(() => ({
  api: { migrateGX: vi.fn(), testGXGateway: vi.fn(), saveGXGateway: vi.fn(), clearGXGateway: vi.fn(), gxGateway: vi.fn().mockResolvedValue({ source: 'none' }), dataSources: vi.fn(), capabilityMatrix: vi.fn(), updateDataProviders: vi.fn() },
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

test('gateway test is explicit, clearing restores env, migration failure never falls back to PUT', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  api.dataSources.mockResolvedValue({ builtin: [], plugins: [], custom: [], errors: [] })
  api.gxGateway.mockResolvedValue({ source: 'none', configured: false })
  api.testGXGateway.mockResolvedValue({ message: '连接成功' })
  api.saveGXGateway.mockResolvedValue({ source: 'local', configured: true, masked_url: 'local***' })
  api.clearGXGateway.mockResolvedValue({ source: 'env', configured: true, masked_url: 'env***' })
  api.capabilityMatrix.mockResolvedValue({ legacy_routes: true, capabilities: [
    { id: 'daily', label: '日K', field: 'daily_data_provider', current: 'demo', default: 'gxquotes', candidates: [], pending: [] },
    { id: 'financial', label: '财务', field: 'financial_data_provider', current: 'tickflow', default: '', candidates: [], pending: [] },
  ] })
  api.migrateGX.mockRejectedValue(new Error('请先停止同步'))
  const node = document.createElement('div')
  document.body.append(node)
  const root = createRoot(node)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const button = (text: string) => [...node.querySelectorAll('button')].find(b => b.textContent === text)!
  const click = async (text: string) => act(async () => { button(text).click() })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><SettingsDataSourcesPanel /></QueryClientProvider>))
    await vi.waitFor(() => expect(button('预览迁移至 GXQuotes')).toBeTruthy())
    expect(api.testGXGateway).not.toHaveBeenCalled()
    const input = node.querySelector<HTMLInputElement>('input[type=password]')!
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!.call(input, ' candidate ')
      input.dispatchEvent(new Event('input', { bubbles: true }))
    })
    await click('测试连接')
    await vi.waitFor(() => expect(node.textContent).toContain('连接成功'))
    expect(api.testGXGateway).toHaveBeenCalledWith('candidate')
    expect(api.saveGXGateway).not.toHaveBeenCalled()
    await click('验证并保存')
    await vi.waitFor(() => expect(node.textContent).toContain('local***'))
    expect(input.value).toBe('')
    await click('清除本地配置')
    await vi.waitFor(() => expect(node.textContent).toContain('env***'))
    await click('预览迁移至 GXQuotes')
    expect(node.textContent).toContain('财务：TickFlow → 待配置')
    expect(api.migrateGX).not.toHaveBeenCalled()
    await act(async () => node.querySelector<HTMLInputElement>('input[type=checkbox]')!.click())
    await click('确认迁移')
    await vi.waitFor(() => expect(node.textContent).toContain('请先停止同步'))
    expect(api.migrateGX).toHaveBeenCalledWith({ daily_data_provider: 'demo', financial_data_provider: 'tickflow' }, true)
    expect(api.updateDataProviders).not.toHaveBeenCalled()
  } finally {
    confirm.mockRestore()
    await act(async () => root.unmount())
    client.clear()
    node.remove()
  }
})
