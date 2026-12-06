import { useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { api } from '@/lib/api'
import { QK } from '@/lib/queryKeys'

export function GXGatewaySection() {
  const qc = useQueryClient()
  const [url, setUrl] = useState('')
  const gateway = useQuery({ queryKey: QK.gxGateway, queryFn: api.gxGateway, retry: false })
  const action = useMutation({
    mutationFn: async (kind: 'test' | 'save' | 'clear') => {
      if (kind === 'test') return (await api.testGXGateway(url.trim() || undefined)).message
      const result = kind === 'save' ? await api.saveGXGateway(url.trim()) : await api.clearGXGateway()
      setUrl('')
      await qc.cancelQueries({ queryKey: QK.gxGateway })
      qc.setQueryData(QK.gxGateway, result)
      for (const queryKey of [QK.dataSources, QK.capabilities, QK.capabilityMatrix, QK.quoteStatus]) {
        void qc.invalidateQueries({ queryKey })
      }
      return kind === 'save' ? '网关已保存' : '本地网关已清除'
    },
  })
  const info = gateway.data
  const button = 'rounded-btn bg-accent/10 text-accent px-3 py-2 disabled:opacity-50'
  return (
    <section className="rounded-card border border-border bg-surface p-4 text-xs text-secondary space-y-2">
      <h3 className="text-sm text-foreground font-medium">GXQuotes 网关</h3>
      <p>请使用已获授权的网关。本地设置优先，清除后使用环境变量 KLINE_API_BASE_URL。</p>
      <p>ETF 覆盖有限，成交明细为 L1 聚合数据，非 Level-2 逐笔。未配置复权因子时仅提供不复权价格，未配置财务源时不更新财务数据。</p>
      {gateway.isPending ? '正在读取配置…' : gateway.isError || !info ? (
        <button onClick={() => gateway.refetch()}>读取失败，点击重试</button>
      ) : (
        <p className="break-all">{info.source === 'local' ? '本地' : info.source === 'env' ? '环境变量' : '待配置'} {info.masked_url} · {info.available ? '可用' : info.status || '未就绪'}</p>
      )}
      <fieldset disabled={!info || action.isPending} className="flex flex-wrap gap-2 min-w-0">
        <input type="password" autoComplete="off" aria-label="GXQuotes 网关地址" placeholder="粘贴网关地址"
          className="min-w-0 flex-auto rounded-btn bg-elevated px-3 py-2" value={url}
          onChange={e => { setUrl(e.target.value); action.reset() }} />
        <button className={button} disabled={!url.trim() && !info?.configured} onClick={() => action.mutate('test')}>测试连接</button>
        <button className={button} disabled={!url.trim()} onClick={() => action.mutate('save')}>验证并保存</button>
        {info?.source === 'local' && <button className={button} onClick={() => {
          if (window.confirm('清除本地网关？若未设置环境变量，GXQuotes 将不可用。')) action.mutate('clear')
        }}>清除本地配置</button>}
      </fieldset>
      {action.isError ? <p role="alert" className="text-danger">{action.error.message}</p>
        : <p role="status">{action.isPending ? '处理中…' : action.data}</p>}
    </section>
  )
}
