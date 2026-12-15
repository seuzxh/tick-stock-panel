// @vitest-environment jsdom
import { act } from 'react'
import { createRoot, type Root } from 'react-dom/client'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { IndexDisplayManager } from './IndexDisplayManager'
import { DEFAULT_DISPLAY_INDEX_IDS } from '@/lib/indexDisplay'

const mocks = vi.hoisted(() => ({
  selected: [] as string[],
  save: vi.fn(),
  close: vi.fn(),
  styles: [
    { board_id: 'gxquotes:style:993001', name: '低价股', code: '993001', change_pct: 0.03196, leader_symbol: '600667.SH', leader_name: '太极实业' },
    { board_id: 'gxquotes:style:993002', name: '高价股', code: '993002', change_pct: -0.00001, leader_symbol: null, leader_name: null },
  ],
  saveResult: true as boolean | Error,
}))

vi.mock('@/lib/indexDisplay', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/indexDisplay')>(),
  useIndexDisplaySelection: () => ({ selectedIds: mocks.selected, saveDisplayIndexSelection: mocks.save.mockImplementation(() => mocks.saveResult) }),
}))
vi.mock('@/lib/useSharedQueries', async importOriginal => ({
  ...await importOriginal<typeof import('@/lib/useSharedQueries')>(),
  useStyleIndices: () => ({ data: { rows: mocks.styles, status: 'ok', message: null }, isLoading: false, isError: false }),
}))

let host: HTMLDivElement
let root: Root

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
  vi.clearAllMocks()
  mocks.selected = [...DEFAULT_DISPLAY_INDEX_IDS]
  mocks.saveResult = true
  host = document.createElement('div')
  document.body.append(host)
  root = createRoot(host)
})

afterEach(async () => {
  await act(async () => root.unmount())
  host.remove()
  document.body.querySelectorAll('[role="dialog"]').forEach(node => node.remove())
})

async function render() {
  await act(async () => root.render(<IndexDisplayManager onClose={mocks.close} />))
}

function checkbox(name: string): HTMLInputElement {
  const input = document.querySelector<HTMLInputElement>(`input[aria-label="选择 ${name}"]`)
  expect(input).not.toBeNull()
  return input!
}

async function clickText(text: string) {
  const button = Array.from(document.querySelectorAll<HTMLButtonElement>('button')).find(item => item.textContent?.trim() === text)
  expect(button).not.toBeUndefined()
  await act(async () => button!.click())
}

it('saves the ordered draft, allows empty selection, and never auto-checks new styles', async () => {
  mocks.selected = ['gxquotes:style:993001']
  await render()
  expect(checkbox('低价股').checked).toBe(true)
  expect(checkbox('高价股').checked).toBe(false)
  await act(async () => checkbox('高价股').click())
  await clickText('保存')
  expect(mocks.save).toHaveBeenCalledExactlyOnceWith(['gxquotes:style:993001', 'gxquotes:style:993002'])

  mocks.save.mockClear()
  mocks.selected = []
  await act(async () => root.unmount())
  root = createRoot(host)
  await render()
  await clickText('保存')
  expect(mocks.save).toHaveBeenCalledExactlyOnceWith([])
})

it('restores defaults and cancel only in the draft until save', async () => {
  await render()
  await act(async () => checkbox('上证指数').click())
  await clickText('恢复默认')
  expect(checkbox('上证指数').checked).toBe(true)
  expect(mocks.save).not.toHaveBeenCalled()
  await clickText('取消')
  expect(mocks.close).toHaveBeenCalledOnce()
  expect(mocks.save).not.toHaveBeenCalled()

  await act(async () => root.unmount())
  root = createRoot(host)
  await render()
  await act(async () => checkbox('上证指数').click())
  await clickText('保存')
  expect(mocks.save).toHaveBeenCalledExactlyOnceWith(DEFAULT_DISPLAY_INDEX_IDS.filter(id => id !== '000001.SH'))
})

it('keeps the draft and dialog open with an explicit error when persistence fails', async () => {
  mocks.saveResult = new Error('浏览器存储空间不足')
  mocks.selected = ['gxquotes:style:993001']
  await render()
  await act(async () => checkbox('高价股').click())
  await clickText('保存')
  expect(mocks.close).not.toHaveBeenCalled()
  expect(document.querySelector('[role="dialog"]')).not.toBeNull()
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('保存失败：浏览器存储空间不足')
  expect(checkbox('低价股').checked).toBe(true)
  expect(checkbox('高价股').checked).toBe(true)
})

it('removes an unavailable style directly from the ordered draft', async () => {
  mocks.selected = ['gxquotes:style:999999', '000001.SH']
  await render()
  const remove = document.querySelector<HTMLButtonElement>('button[aria-label="移除 999999"]')
  expect(remove).not.toBeNull()
  await act(async () => remove!.click())
  expect(document.querySelector('[aria-label="勾选顺序"]')?.textContent).not.toContain('999999')
  await clickText('保存')
  expect(mocks.save).toHaveBeenCalledExactlyOnceWith(['000001.SH'])
})

it('searches names and codes without changing the draft', async () => {
  await render()
  const search = document.querySelector<HTMLInputElement>('input[aria-label="搜索分类"]')!
  await act(async () => {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set!
    setter.call(search, '993001')
    search.dispatchEvent(new Event('change', { bubbles: true }))
    search.dispatchEvent(new Event('input', { bubbles: true }))
  })
  expect(document.querySelector('[role="dialog"]')?.textContent).toContain('低价股')
  expect(document.querySelector('[role="dialog"]')?.textContent).not.toContain('高价股')
  expect(mocks.save).not.toHaveBeenCalled()
})
