import type { CapabilityRoute, ProviderField } from '@/lib/api'

export function matrixRoutes(
  caps: readonly Pick<CapabilityRoute, 'field' | 'default' | 'current'>[],
  mode: 'default' | 'current' | 'migrate',
  keepExtras = false,
) {
  const routes: Partial<Record<ProviderField, string>> = {}
  for (const cap of caps) {
    if (!cap.field) continue
    const replace = mode === 'migrate' && (!cap.current || cap.current === 'tickflow')
      && !(keepExtras && !cap.default)
    routes[cap.field] = mode === 'default' || replace ? cap.default : cap.current
  }
  return routes
}

/**
 * 计算「一键套用」的目标路由: 该源声明了哪个数据集, 就接管对应能力;
 * 未声明的能力不提交, 由后端合并保留当前路由。
 *
 * 能力清单取自后端能力矩阵 (dataset id 与能力 field 的单一权威), 不在前端
 * 手写字段列表 —— 手写清单会漏掉新增能力 (depth5 / full_minute 就这样被漏过,
 * 点「套用」后这两个能力仍停在旧数据源)。
 *
 * 矩阵未加载时 fail-closed 抛错, 而不是把全部路由重置成默认源。
 */
export function buildProviderRouting(
  provider: string,
  datasets: readonly string[],
  capabilities: readonly Pick<CapabilityRoute, 'id' | 'field'>[],
): Partial<Record<ProviderField, string>> {
  if (!capabilities.length) {
    throw new Error('能力矩阵未加载, 无法套用数据源, 请稍后重试')
  }
  const supported = new Set(datasets)
  if (provider === 'tickflow') supported.delete('trade_detail')
  const routing: Partial<Record<ProviderField, string>> = {}
  for (const cap of capabilities) {
    if (!cap.field) continue // 不可路由能力 (仅 TickFlow 提供) 没有偏好字段
    if (supported.has(cap.id)) routing[cap.field] = provider
  }
  return routing
}
