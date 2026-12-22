// @vitest-environment jsdom
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { expect, test, vi } from 'vitest'
import { QK } from '@/lib/queryKeys'
import { SettingsDataSourcesPanel } from './DataSources'

const { api, toast } = vi.hoisted(() => ({
  api: { preferences: vi.fn().mockResolvedValue({}), updateTradingCalendar: vi.fn(), migrateGX: vi.fn(), testGXGateway: vi.fn(), saveGXGateway: vi.fn(), clearGXGateway: vi.fn(), gxGateway: vi.fn().mockResolvedValue({ source: 'none' }), dataSources: vi.fn(), capabilityMatrix: vi.fn(), updateDataProviders: vi.fn() },
  toast: vi.fn(),
}))
vi.mock('@/lib/api', () => ({ api }))
vi.mock('@/components/Toast', () => ({ toast }))
vi.mock('@/extensions/ExtensionSlot', () => ({ ExtensionSlot: () => null }))
vi.mock('@/lib/useSharedQueries', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/useSharedQueries')>(),
  useCapabilities: () => ({ data: undefined }),
}))

test('apply requires confirmation, lists retained routes and submits only declared capabilities', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  api.dataSources.mockResolvedValue({ builtin: [], plugins: [{
    name: 'demo', display_name: '演示源', datasets: ['daily'], available: true,
  }], custom: [], errors: [] })
  api.capabilityMatrix.mockResolvedValue({ capabilities: [
    { id: 'daily', label: '日K', field: 'daily_data_provider', effective: 'old', effective_display: '原来源', candidates: [], pending: [], usable: false },
    { id: 'financial', label: '财务数据', field: 'financial_data_provider', effective: 'missing', effective_display: '失效来源', candidates: [], pending: [], usable: false },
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
  const target = {
    daily_data_provider: 'demo', financial_data_provider: 'akshare', adj_factor_provider: 'baostock',
    instruments_data_provider: 'gxquotes', realtime_data_provider: 'gxquotes', minute_data_provider: '',
    full_minute_data_provider: 'gxquotes', depth5_data_provider: 'gxquotes', trade_detail_data_provider: 'gxquotes',
  }
  const blocked = ['请先配置内置 iFinD']
  const firstPreview = {
    migration: { pending: true, revision: 'revision-3', target: { ...target, trading_calendar_provider: 'ifind' }, blockers: blocked },
    capabilities: Object.keys(target).map(field => ({
      id: field, label: field, field, current: field === 'daily_data_provider' ? 'demo' : '', candidates: [], pending: [],
    })),
  }
  api.capabilityMatrix.mockResolvedValue(firstPreview)
  api.migrateGX.mockImplementationOnce(async () => {
    api.capabilityMatrix.mockResolvedValue({
      migration: { pending: true, revision: 'revision-4', target: { ...target, daily_data_provider: 'gxquotes' }, blockers: [] },
      capabilities: [{ id: 'daily', label: '日 K', field: 'daily_data_provider', current: 'demo', candidates: [], pending: [] }],
    })
    throw Object.assign(new Error('设置已变更'), { status: 409 })
  })
  const node = document.createElement('div')
  document.body.append(node)
  const root = createRoot(node)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const button = (text: string) => [...node.querySelectorAll('button')].find(b => b.textContent === text)!
  const click = async (text: string) => act(async () => { button(text).click() })
  const confirm = vi.spyOn(window, 'confirm').mockReturnValue(true)
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><SettingsDataSourcesPanel /></QueryClientProvider>))
    await vi.waitFor(() => expect(button('预览数据源迁移')).toBeTruthy())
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
    await click('预览数据源迁移')
    expect(node.textContent).not.toMatch(/TickFlow|保留旧源|切换端点/i)
    expect(node.textContent).toContain('交易日历：切换到 iFinD')
    expect(node.textContent).toContain('清除已停用数据源的本地凭据')
    for (const name of ['GXQuotes', 'AKShare', 'BaoStock', '保留 demo', '停用']) expect(node.textContent).toContain(name)
    expect(api.migrateGX).not.toHaveBeenCalled()
    expect(button('确认迁移').disabled).toBe(true)
    api.capabilityMatrix.mockResolvedValue({ ...firstPreview, migration: { ...firstPreview.migration, blockers: [] } })
    await act(async () => client.invalidateQueries({ queryKey: QK.capabilityMatrix }))
    await vi.waitFor(() => expect(button('确认迁移').disabled).toBe(false))
    expect(node.textContent).not.toContain(blocked[0])
    await click('确认迁移')
    await vi.waitFor(() => expect(node.textContent).toContain('设置已变更'))
    expect(api.migrateGX).toHaveBeenCalledWith('revision-3')
    expect(api.migrateGX).toHaveBeenCalledTimes(1)
    expect(button('确认迁移')).toBeUndefined()
    api.migrateGX.mockImplementationOnce(async () => {
      api.capabilityMatrix.mockResolvedValue({ migration: { pending: false }, capabilities: [{
        id: 'daily', label: '日 K', field: 'daily_data_provider', current: 'gxquotes', usable: true,
        effective: 'gxquotes', effective_display: '已迁入的日线源', candidates: [], pending: [],
      }] })
      return target
    })
    await vi.waitFor(() => expect(button('预览数据源迁移')?.disabled).toBe(false))
    await click('预览数据源迁移')
    expect(node.textContent).not.toContain('交易日历：切换到')
    await click('确认迁移')
    await vi.waitFor(() => expect(button('预览数据源迁移')).toBeUndefined())
    expect(node.textContent).toContain('已迁入的日线源')
    expect(api.migrateGX).toHaveBeenCalledTimes(2)
    expect(api.migrateGX).toHaveBeenLastCalledWith('revision-4')
    expect(api.updateDataProviders).not.toHaveBeenCalled()
  } finally {
    confirm.mockRestore()
    await act(async () => root.unmount())
    client.clear()
    node.remove()
  }
})

test('calendar selection persists separately, keeps unavailable selection visible and rolls back errors', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  api.preferences.mockResolvedValue({ trading_calendar_provider: 'baostock' })
  api.dataSources.mockResolvedValue({ builtin: [], plugins: [
    { name: 'baostock', display_name: 'BaoStock', datasets: ['adj_factor'], available: false },
    { name: 'ifind', origin: 'builtin', display_name: 'iFinD', datasets: ['adj_factor', 'financial'], available: true, runtime: 'none', api_key_env: 'IFIND_API_KEY' },
  ], custom: [], errors: [] })
  api.capabilityMatrix.mockResolvedValue({ capabilities: [] })
  api.updateTradingCalendar.mockRejectedValueOnce(new Error('无权限')).mockImplementation(async provider => {
    const saved = { trading_calendar_provider: provider }
    api.preferences.mockResolvedValue(saved)
    return saved
  })
  const node = document.createElement('div')
  const root = createRoot(node)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const select = () => node.querySelector<HTMLSelectElement>('select[aria-label="交易日历来源"]')!
  const change = async (provider: string) => act(async () => {
    select().value = provider
    select().dispatchEvent(new Event('change', { bubbles: true }))
  })
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><SettingsDataSourcesPanel /></QueryClientProvider>))
    await vi.waitFor(() => expect(select()?.value).toBe('baostock'))
    expect(select().selectedOptions[0].textContent).toContain('不可用')
    expect(api.updateTradingCalendar).not.toHaveBeenCalled()
    expect([...node.querySelectorAll('button')].filter(button => button.textContent === '套用')).toHaveLength(1)
    const ifindCard = [...node.querySelectorAll('span')].find(span => span.textContent === 'iFinD')
    await act(async () => ifindCard?.click())
    expect(node.querySelector('input[aria-label="iFinD Refresh Token"]')).not.toBeNull()
    expect(node.textContent).toContain('交易日历、复权因子、财务和板块')
    await change('baostock')
    await vi.waitFor(() => expect(node.textContent).toContain('无权限'))
    expect(select().value).toBe('baostock')
    expect(select().querySelector<HTMLOptionElement>('option[value="ifind"]')?.disabled).toBe(false)
    const matrixReads = api.capabilityMatrix.mock.calls.length
    await change('ifind')
    await vi.waitFor(() => expect(select().value).toBe('ifind'))
    expect(api.capabilityMatrix.mock.calls.length).toBeGreaterThan(matrixReads)
    expect(api.updateTradingCalendar).toHaveBeenLastCalledWith('ifind')
    await change('')
    await vi.waitFor(() => expect(select().value).toBe(''))
    expect(api.updateTradingCalendar).toHaveBeenLastCalledWith('')
    expect(api.updateDataProviders).not.toHaveBeenCalled()
  } finally {
    await act(async () => root.unmount())
    client.clear()
  }
})

test('same-name external iFinD stays a quote plugin and uses its own key label', async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  api.preferences.mockResolvedValue({ trading_calendar_provider: 'ifind' })
  api.dataSources.mockResolvedValue({ builtin: [], plugins: [
    { name: 'ifind', origin: 'external', display_name: '旧版行情插件', datasets: ['daily'],
      available: true, runtime: 'none', api_key_env: 'LEGACY_IFIND_KEY' },
  ], custom: [], errors: [] })
  api.capabilityMatrix.mockResolvedValue({ capabilities: [] })
  const node = document.createElement('div')
  const root = createRoot(node)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const option = () => node.querySelector<HTMLOptionElement>('select[aria-label="交易日历来源"] option[value="ifind"]')
  const card = () => [...node.querySelectorAll('span')].find(span => span.textContent === '旧版行情插件')
  try {
    await act(async () => root.render(<QueryClientProvider client={client}><SettingsDataSourcesPanel /></QueryClientProvider>))
    await vi.waitFor(() => expect(card()).toBeTruthy())
    await act(async () => card()?.click())
    expect(option()?.selected).toBe(true)
    expect(option()?.disabled).toBe(true)
    expect(option()?.textContent).toContain('不可用')
    expect(node.querySelector('input[aria-label="旧版行情插件 API Key"]')).not.toBeNull()
    expect(node.querySelector('input[aria-label$="Refresh Token"]')).toBeNull()
  } finally {
    await act(async () => root.unmount())
    client.clear()
  }
})
