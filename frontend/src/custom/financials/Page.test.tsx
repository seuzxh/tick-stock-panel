import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, it, vi } from 'vitest'
import { Financials } from './Page'

vi.mock('@/lib/useSharedQueries', () => ({
  useCapabilities: () => ({ data: { capabilities: { financial: {} } } }),
  useCapabilityMatrix: () => ({}),
}))
vi.mock('@/lib/useFinancials', () => ({
  useFinancialStatus: () => ({ data: {
    available: false,
    reason: 'GXQuotes 财务报表尚未核验',
    historical_turnover_reason: '历史股本不可用，新计算的历史换手率为空',
  } }),
  useFinancialSync: () => ({}),
}))
vi.mock('@/lib/useLastStock', () => ({ useLastStock: () => ({}) }))

describe('financial availability', () => {
  it('shows the server reason even when an old capability is cached', () => {
    const html = renderToStaticMarkup(<Financials />)
    expect(html).toContain('GXQuotes 财务报表尚未核验')
    expect(html).toContain('历史换手率为空')
    expect(html).not.toContain('前往数据源配置')
    expect(html).not.toContain('需付费')
    expect(html).not.toContain('立即同步')
  })
})
