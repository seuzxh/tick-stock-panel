// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from 'vitest'
import { act } from 'react'
import { createRoot } from 'react-dom/client'
import {
  CORE_INDEXES,
  DEFAULT_DISPLAY_INDEX_IDS,
  buildDisplayIndexItems,
  parseDisplayIndexSelection,
  readDisplayIndexSelection,
  useIndexDisplaySelection,
} from './indexDisplay'

beforeEach(() => localStorage.clear())

describe('display index selection', () => {
  it('defaults to the four core indices but preserves an explicit empty selection', () => {
    expect(parseDisplayIndexSelection(null)).toEqual(DEFAULT_DISPLAY_INDEX_IDS)
    expect(parseDisplayIndexSelection({ v: 1, ids: [] })).toEqual([])
    expect(parseDisplayIndexSelection({ v: 1, ids: ['399006.SZ', '000001.SH'] })).toEqual(['399006.SZ', '000001.SH'])
    localStorage.setItem('tsp-display-index-selection', JSON.stringify({ v: 1, ids: ['399006.SZ'] }))
    expect(readDisplayIndexSelection()).toEqual(['399006.SZ'])
    localStorage.setItem('tsp-display-index-selection', JSON.stringify({ v: 1, ids: [] }))
    expect(readDisplayIndexSelection()).toEqual([])
    expect(CORE_INDEXES.map(item => item.symbol)).toEqual(DEFAULT_DISPLAY_INDEX_IDS)
  })

  it('returns a storage failure without publishing the new selection', async () => {
    Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true })
    const setItem = Storage.prototype.setItem
    Storage.prototype.setItem = () => { throw new DOMException('quota', 'QuotaExceededError') }
    let result: ReturnType<ReturnType<typeof useIndexDisplaySelection>['saveDisplayIndexSelection']> | undefined
    let selected: string[] = []
    const host = document.createElement('div')
    const root = createRoot(host)
    function Probe() {
      const hook = useIndexDisplaySelection()
      selected = hook.selectedIds
      return <button onClick={() => { result = hook.saveDisplayIndexSelection(['399006.SZ']) }}>save</button>
    }
    try {
      await act(async () => root.render(<Probe />))
      await act(async () => host.querySelector('button')!.click())
      expect(result).toBeInstanceOf(Error)
      expect(selected).toEqual(DEFAULT_DISPLAY_INDEX_IDS)
      expect(localStorage.getItem('tsp-display-index-selection')).toBeNull()
    } finally {
      Storage.prototype.setItem = setItem
      await act(async () => root.unmount())
      host.remove()
    }
  })

  it('deduplicates ordered IDs and rejects ordinary indices as style selections', () => {
    expect(parseDisplayIndexSelection({ v: 1, ids: [
      '000001.SH', 'gxquotes:style:993001', '000001.SH', '000300.SH', 'gxquotes:style:',
      'other:style:993002', 'gxquotes:style:growth', 'gxquotes:style:99301', 'gxquotes:style:993001.SH',
    ] })).toEqual(['000001.SH', 'gxquotes:style:993001'])
  })

  it('builds display items only from the saved order without auto-selecting new styles', () => {
    const items = buildDisplayIndexItems(
      ['gxquotes:style:993001', 'gxquotes:style:993002', 'other:style:993001'],
      [],
      [
        { board_id: 'gxquotes:style:993001', name: '低价股', code: '993001', change_pct: 0.03196, leader_symbol: null, leader_name: null },
        { board_id: 'other:style:993002', name: '不应冒充GX', code: '993002', change_pct: -0.01, leader_symbol: null, leader_name: null },
      ],
    )
    expect(items.map(item => item.id)).toEqual(['gxquotes:style:993001', 'gxquotes:style:993002', 'other:style:993001'])
    expect(items[0].name).toBe('低价股')
    expect(items[1].quoteUnavailable).toBe(true)
    expect(items[2].quoteUnavailable).toBe(true)
  })
})
