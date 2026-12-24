// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { SelectedIndexList } from './SelectedIndexList'

const mocks = vi.hoisted(() => ({
  selected: ['000001.SH', 'gxquotes:style:993001', 'gxquotes:style:993002'] as string[],
  manage: vi.fn(),
  enabled: [] as boolean[],
}))

vi.mock('@/lib/indexDisplay', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/indexDisplay')>(),
  useIndexDisplaySelection: () => ({ selectedIds: mocks.selected, saveDisplayIndexSelection: vi.fn() }),
}))
vi.mock('@/lib/useSharedQueries', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/useSharedQueries')>(),
  useStyleIndices: (enabled: boolean) => {
    mocks.enabled.push(enabled)
    return {
      data: { rows: [
        { board_id: 'gxquotes:style:993001', name: '低价股', code: '993001', change_pct: 0.03196, leader_symbol: '600667.SH', leader_name: '太极实业' },
        { board_id: 'gxquotes:style:993002', name: '高价股', code: '993002', change_pct: null, leader_symbol: null, leader_name: null },
      ], status: 'ok', message: null },
      isLoading: false,
      isError: false,
    }
  },
}))

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  mocks.enabled.length = 0
  mocks.selected = ['000001.SH', 'gxquotes:style:993001', 'gxquotes:style:993002']
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
})

async function render(historical = false) {
  await act(async () => root.render(
    <MemoryRouter><SelectedIndexList
      coreRows={[{ symbol: '000001.SH', name: '上证指数', last_price: null, change_pct: null }]}
      historical={historical}
      onManage={mocks.manage}
    /></MemoryRouter>,
  ))
}

it('converts style ratios to percentages and keeps missing quotes neutral', async () => {
  await render()
  const cards = host.querySelectorAll<HTMLElement>('[data-index-card]')
  expect(cards).toHaveLength(3)
  expect(cards[1].textContent).toContain('+3.20%')
  expect(cards[1].querySelector('a')).toBeNull()
  expect(cards[1].textContent).not.toContain('0.04%')
  expect(cards[0].textContent).toContain('--')
  expect(cards[0].querySelector('svg')).toBeNull()
  expect(cards[2].textContent).toContain('--')
  expect(cards[2].querySelector('svg')).toBeNull()
  expect(host.querySelector('[data-index-scroll]')?.className).toContain('overflow-x-auto')
})

it('keeps management reachable for an explicit empty selection', async () => {
  mocks.selected = []
  await render()
  expect(host.textContent).toContain('未选择展示指数')
  const manage = host.querySelector<HTMLButtonElement>('button[aria-label="管理指数与风格"]')!
  expect(manage).not.toBeNull()
  await act(async () => manage.click())
  expect(mocks.manage).toHaveBeenCalledOnce()
})

it('does not mix realtime styles into a historical overview', async () => {
  await render(true)
  expect(host.querySelectorAll('[data-index-card]')).toHaveLength(1)
  expect(host.textContent).not.toContain('低价股')
  expect(host.textContent).toContain('历史日期不显示实时风格')
  expect(mocks.enabled).toContain(false)
})
