// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { StyleIndexBrowser } from './StyleIndexBrowser'
import { IndexDisplayManager } from './IndexDisplayManager'

const mocks = vi.hoisted(() => ({
  enabled: [] as boolean[],
  preview: vi.fn(),
  manage: vi.fn(),
}))

vi.mock('@/lib/useSharedQueries', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/useSharedQueries')>(),
  useStyleIndices: (enabled: boolean) => {
    mocks.enabled.push(enabled)
    return { data: { status: 'ok', message: null, rows: [
      { board_id: 'gxquotes:style:993001', name: '低价股', code: '993001', change_pct: 0.03196, leader_symbol: '600667.SH', leader_name: '太极实业' },
      { board_id: 'gxquotes:style:993002', name: '高价股', code: '993002', change_pct: null, leader_symbol: null, leader_name: null },
    ] }, isLoading: false, isError: false }
  },
}))
vi.mock('@/extensions/stockPreview', () => ({ openStockPreview: mocks.preview }))
vi.mock('@/lib/indexDisplay', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/indexDisplay')>(),
  useIndexDisplaySelection: () => ({ selectedIds: [], saveDisplayIndexSelection: vi.fn() }),
}))

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  mocks.enabled.length = 0
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

it('browses all styles with explicit percentages, highlights the target and opens only a real leader stock', async () => {
  await act(async () => root.render(<StyleIndexBrowser search="" selectedCode="993001" onManage={mocks.manage} />))
  expect(mocks.enabled).toContain(true)
  expect(host.textContent).toContain('+3.20%')
  expect(host.textContent).toContain('高价股')
  expect(host.textContent).toContain('领涨 --')
  expect(host.querySelector('#style-993001')?.className).toContain('border-accent/50')
  const cards = host.querySelectorAll('article')
  expect(cards[1].querySelectorAll('svg')).toHaveLength(0)
  const leader = host.querySelector<HTMLButtonElement>('button[title="查看领涨股 太极实业"]')!
  await act(async () => leader.click())
  expect(mocks.preview).toHaveBeenCalledExactlyOnceWith({ symbol: '600667.SH', name: '太极实业' })
  expect(mocks.manage).not.toHaveBeenCalled()
})

it('preselects a style in the manager without saving until confirmation', async () => {
  let managerBoardId = ''
  mocks.manage.mockImplementation((boardId: string) => { managerBoardId = boardId })
  await act(async () => root.render(<StyleIndexBrowser search="" onManage={mocks.manage} />))
  const add = Array.from(host.querySelectorAll<HTMLButtonElement>('button')).find(button => button.textContent === '加入展示')!
  await act(async () => add.click())
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 0)) })
  expect(mocks.manage).toHaveBeenCalledWith('gxquotes:style:993001')
  await act(async () => root.render(<IndexDisplayManager initialSelectedId={managerBoardId} onClose={vi.fn()} />))
  expect(document.querySelector<HTMLInputElement>('input[aria-label="选择 低价股"]')?.checked).toBe(true)
})

it('shows a distinct empty search result', async () => {
  await act(async () => root.render(<StyleIndexBrowser search="not-found" onManage={mocks.manage} />))
  expect(host.textContent).toContain('没有匹配“not-found”的风格')
  expect(host.querySelectorAll('article')).toHaveLength(0)
})
