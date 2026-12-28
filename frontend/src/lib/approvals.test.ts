import { expect, it } from 'vitest'
import { isChanged, sectionApproval } from './approvals'

const rows = ['a', 'b', 'c'].map((id) => ({ id }))
const set = (...ids: string[]) => new Set(ids)

it('saves a section together with the stored approvals of the others', () => {
  // c was unticked in another section, which is not saved here
  expect(sectionApproval(rows, rows.slice(0, 2), set('b'), set('a', 'c'))).toEqual(['b', 'c'])
})

it('leaves out approvals the report no longer has', () => {
  expect(sectionApproval(rows, rows.slice(0, 1), set('a'), set('old'))).toEqual(['a'])
})

it('sees a difference in both directions and ignores rows of an older report', () => {
  expect(isChanged(rows, set('a'), set('a', 'old'))).toBe(false)
  expect(isChanged(rows, set('a', 'b'), set('a'))).toBe(true)
  expect(isChanged(rows, set(), set('a'))).toBe(true)
})
