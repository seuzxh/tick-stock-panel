import { describe, expect, it } from 'vitest'
import type { CapabilityRoute, ProviderField } from '@/lib/api'
import { matrixRoutes, buildProviderRouting } from '@/lib/provider-routing'

/** 与后端能力注册表同形的路由能力 (id = 数据集名, field = 偏好字段)。 */
const CAPS: Pick<CapabilityRoute, 'id' | 'field'>[] = [
  { id: 'instruments', field: 'instruments_data_provider' },
  { id: 'daily', field: 'daily_data_provider' },
  { id: 'adj_factor', field: 'adj_factor_provider' },
  { id: 'realtime', field: 'realtime_data_provider' },
  { id: 'minute', field: 'minute_data_provider' },
  { id: 'depth5', field: 'depth5_data_provider' },
  { id: 'financial', field: 'financial_data_provider' },
  { id: 'full_minute', field: 'full_minute_data_provider' },
  { id: 'trade_detail', field: 'trade_detail_data_provider' },
]

const ALL_FIELDS: ProviderField[] = [
  'instruments_data_provider',
  'daily_data_provider',
  'adj_factor_provider',
  'realtime_data_provider',
  'minute_data_provider',
  'depth5_data_provider',
  'financial_data_provider',
  'full_minute_data_provider',
  'trade_detail_data_provider',
]

const DEMO = 'demo_source'

describe('buildProviderRouting', () => {
  it('接管声明过的全部能力, 包括 depth5 与 full_minute', () => {
    const routing = buildProviderRouting(
      DEMO,
      ['instruments', 'realtime', 'depth5', 'daily', 'minute', 'full_minute', 'trade_detail'],
      CAPS,
    )
    expect(routing.daily_data_provider).toBe(DEMO)
    expect(routing.instruments_data_provider).toBe(DEMO)
    expect(routing.realtime_data_provider).toBe(DEMO)
    expect(routing.minute_data_provider).toBe(DEMO)
    expect(routing.depth5_data_provider).toBe(DEMO)
    expect(routing.full_minute_data_provider).toBe(DEMO)
    expect(routing.trade_detail_data_provider).toBe(DEMO)
  })

  it('未声明的能力不提交, 保留已有路由', () => {
    const routing = buildProviderRouting(
      DEMO,
      ['realtime', 'depth5', 'daily', 'minute', 'full_minute', 'trade_detail'],
      CAPS,
    )
    expect(routing.adj_factor_provider).toBeUndefined()
    expect(routing.financial_data_provider).toBeUndefined()
  })

  it('无声明能力时不修改任何路由', () => {
    const routing = buildProviderRouting(DEMO, [], CAPS)
    expect(routing).toEqual({})
  })

  it('只提交已声明的六项能力', () => {
    // 声明 6 项 (无 financial) 的源
    const routing = buildProviderRouting(
      DEMO,
      ['realtime', 'depth5', 'daily', 'adj_factor', 'minute', 'full_minute'],
      CAPS,
    )
    expect(routing.adj_factor_provider).toBe(DEMO)
    expect(routing.financial_data_provider).toBeUndefined()
    expect(Object.keys(routing).sort()).toEqual([
      'adj_factor_provider',
      'daily_data_provider',
      'depth5_data_provider',
      'full_minute_data_provider',
      'minute_data_provider',
      'realtime_data_provider',
    ])
  })

  it('能力矩阵未加载时 fail-closed 抛错', () => {
    expect(() => buildProviderRouting(DEMO, ['daily'], [])).toThrow(/能力矩阵未加载/)
  })

  it('不可路由能力 (field=null) 被跳过', () => {
    const routing = buildProviderRouting(DEMO, ['daily'], [
      { id: 'daily', field: 'daily_data_provider' },
      { id: 'read_only', field: null },
    ])
    expect(routing.daily_data_provider).toBe(DEMO)
    expect(routing).toEqual({ daily_data_provider: DEMO })
  })

  const rows = CAPS.map(cap => ({
    ...cap, current: cap.id === 'daily' ? 'custom' : '',
    default: ['adj_factor', 'financial'].includes(cap.id) ? '' : 'gxquotes',
  }))
  it('恢复矩阵默认值，包括待配置项', () => {
    const result = matrixRoutes(rows, 'default')
    expect(Object.keys(result).sort()).toEqual([...ALL_FIELDS].sort())
    expect(Object.values(result).filter(v => v === 'gxquotes')).toHaveLength(7)
    expect(result).toMatchObject({ financial_data_provider: '', adj_factor_provider: '' })
  })
  it('读取当前来源时保留第三方和停用选择', () => {
    expect(matrixRoutes(rows, 'current')).toMatchObject({ daily_data_provider: 'custom', minute_data_provider: '' })
    expect(buildProviderRouting('demo', ['trade_detail'], CAPS)).toEqual({ trade_detail_data_provider: 'demo' })
  })
})
