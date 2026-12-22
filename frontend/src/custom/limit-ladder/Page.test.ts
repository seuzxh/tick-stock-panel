// @vitest-environment jsdom
import { expect, it } from 'vitest'
import { buildExtColumnsParam } from './Page'

it('requests a shared concept/industry field once while preserving both display configurations', () => {
  const fields = {
    concept: { field: 'custom_tags.标签' },
    industry: { field: 'custom_tags.标签' },
  }
  const before = JSON.stringify(fields)
  expect(buildExtColumnsParam(fields)).toBe('custom_tags.标签')
  expect(JSON.stringify(fields)).toBe(before)
})

it('preserves distinct fields in concept/industry order', () => {
  expect(buildExtColumnsParam({
    concept: { field: 'custom_tags.标签' },
    industry: { field: 'custom_group.分组' },
  })).toBe('custom_tags.标签,custom_group.分组')
})

it('keeps an optional single field and omits the parameter when no field is selected', () => {
  expect(buildExtColumnsParam({ industry: { field: 'custom_group.分组' } }))
    .toBe('custom_group.分组')
  expect(buildExtColumnsParam({ concept: { field: '' } })).toBeUndefined()
})
