import { useCallback, useEffect, useState } from 'react'
import type { IndexQuote, StyleIndex } from './api'

export const CORE_INDEXES = [
  { symbol: '000001.SH', name: '上证指数' },
  { symbol: '399001.SZ', name: '深证成指' },
  { symbol: '399006.SZ', name: '创业板指' },
  { symbol: '000680.SH', name: '科创综指' },
] as const

export const DEFAULT_DISPLAY_INDEX_IDS = CORE_INDEXES.map(item => item.symbol)
export const STYLE_INDEX_PREFIX = 'gxquotes:style:'
const STYLE_INDEX_ID = /^gxquotes:style:\d{6}$/
const SELECTION_KEY = 'tsp-display-index-selection'
const CHANGE_EVENT = 'tsp-display-index-selection-change'

export interface DisplayIndexSelection {
  v: 1
  ids: string[]
}

export function isStyleIndexId(id: string): boolean {
  return STYLE_INDEX_ID.test(id)
}

function isCoreIndexId(id: string): boolean {
  return CORE_INDEXES.some(item => item.symbol === id)
}

export function parseDisplayIndexSelection(value: unknown): string[] {
  if (value === null || value === undefined) return [...DEFAULT_DISPLAY_INDEX_IDS]
  if (typeof value !== 'object' || Array.isArray(value)) return [...DEFAULT_DISPLAY_INDEX_IDS]
  const selection = value as Partial<DisplayIndexSelection>
  if (selection.v !== 1 || !Array.isArray(selection.ids)) return [...DEFAULT_DISPLAY_INDEX_IDS]
  return [...new Set(selection.ids.filter((id): id is string =>
    typeof id === 'string' && (isCoreIndexId(id) || isStyleIndexId(id)),
  ))]
}

export function readDisplayIndexSelection(): string[] {
  try {
    const raw = localStorage.getItem(SELECTION_KEY)
    return parseDisplayIndexSelection(raw === null ? null : JSON.parse(raw))
  } catch {
    return [...DEFAULT_DISPLAY_INDEX_IDS]
  }
}

export function useIndexDisplaySelection() {
  const [selectedIds, setSelectedIds] = useState(readDisplayIndexSelection)
  useEffect(() => {
    const refresh = () => setSelectedIds(readDisplayIndexSelection())
    const onStorage = (event: StorageEvent) => {
      if (event.key === SELECTION_KEY) refresh()
    }
    window.addEventListener(CHANGE_EVENT, refresh)
    window.addEventListener('storage', onStorage)
    return () => {
      window.removeEventListener(CHANGE_EVENT, refresh)
      window.removeEventListener('storage', onStorage)
    }
  }, [])
  const saveDisplayIndexSelection = useCallback((ids: string[]): true | Error => {
    try {
      localStorage.setItem(SELECTION_KEY, JSON.stringify({ v: 1, ids }))
    } catch (error) {
      return error instanceof Error ? error : new Error('浏览器本地存储不可用')
    }
    setSelectedIds(ids)
    window.dispatchEvent(new Event(CHANGE_EVENT))
    return true
  }, [])
  return { selectedIds, saveDisplayIndexSelection }
}

export type DisplayIndexItem = {
  id: string
  name: string
  code: string
  kind: 'core' | 'style'
  point: number | null
  changePct: number | null
  quoteUnavailable?: boolean
  leader?: { symbol: string; name: string | null }
}

export function buildDisplayIndexItems(
  selectedIds: readonly string[],
  coreRows: readonly IndexQuote[],
  styleRows: readonly StyleIndex[],
): DisplayIndexItem[] {
  const coreById = new Map(coreRows.map(row => [row.symbol, row]))
  const coreDefaults = new Map<string, { symbol: string; name: string }>(CORE_INDEXES.map(item => [item.symbol, item]))
  const styleById = new Map(styleRows.filter(row => isStyleIndexId(row.board_id)).map(row => [row.board_id, row]))
  return selectedIds.map(id => {
    if (id.includes(':style:')) {
      const row = styleById.get(id)
      return {
        id,
        name: row?.name || id.slice(STYLE_INDEX_PREFIX.length),
        code: row?.code || id.slice(STYLE_INDEX_PREFIX.length),
        kind: 'style',
        point: null,
        changePct: typeof row?.change_pct === 'number' ? row.change_pct * 100 : null,
        quoteUnavailable: !row,
        leader: row?.leader_symbol ? { symbol: row.leader_symbol, name: row.leader_name } : undefined,
      }
    }
    const row = coreById.get(id)
    const fallback = coreDefaults.get(id)
    const changePct = row?.change_pct
    return {
      id,
      name: row?.name || fallback?.name || id,
      code: id,
      kind: 'core',
      point: row?.last_price ?? row?.close ?? null,
      changePct: typeof changePct === 'number' ? changePct : null,
    }
  })
}
