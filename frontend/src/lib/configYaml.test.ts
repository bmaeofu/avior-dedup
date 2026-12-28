import { expect, it } from 'vitest'
import { parse } from 'yaml'
import template from '../../../src/avior_dedup/move_transcoded/default_config.yaml?raw'
import { applyConfigChanges } from './configYaml'

const text = template.replace(/\r\n/g, '\n')
const data = () => parse(text) as Record<string, any>
const comments = (yaml: string) => yaml.split('\n').filter((line) => line.trim().startsWith('#'))

it('changes nothing when nothing was edited', () => {
  expect(applyConfigChanges(text, data(), data())).toBe(text)
})

it('keeps every other line when one value changes', () => {
  const result = applyConfigChanges(text, data(), { ...data(), pool_min_occurrences: 7 })
  const before = text.split('\n')
  const after = result.split('\n')
  expect(after).toHaveLength(before.length)
  expect(after.filter((line, i) => line !== before[i])).toEqual(['pool_min_occurrences: 7'])
})

it.each(Object.keys(data()))('reads back an edited %s and keeps the comments', (key) => {
  const after = data()
  const value = after[key]
  if (Array.isArray(value)) after[key] = [...value, 'neu: "x" # y']
  else if (value && typeof value === 'object') {
    const first = Object.keys(value)[0]
    after[key] = { ...value, [first]: Array.isArray(value[first]) ? ['neu'] : 'neu' }
  } else after[key] = typeof value === 'number' ? value + 1 : `${value}/neu`
  const result = applyConfigChanges(text, data(), after)
  expect(parse(result)).toEqual(after)
  // comments inside the changed key may go, all others stay
  expect(comments(text).filter((line) => !line.startsWith(' ')).every((line) => result.includes(line))).toBe(true)
})

it('adds a key the file does not have', () => {
  const after = { ...data(), known_series: { Tatort: 'krimi' } }
  const result = applyConfigChanges(text, data(), after)
  expect(parse(result)).toEqual(after)
  expect(result.startsWith(text.trimEnd())).toBe(true)
})

it('removes a key the server no longer knows', () => {
  const old = '# oben\nsearches_xml: "x"\n# Mitte\na: 1 # eins\nb: 2\n'
  expect(applyConfigChanges(old, { a: 1, b: 2 }, { a: 1, b: 3 })).toBe('# oben\n# Mitte\na: 1 # eins\nb: 3\n')
})

it('keeps the comment behind a changed value', () => {
  expect(applyConfigChanges('a: 1 # eins\nb: [x]\n', { a: 1, b: ['x'] }, { a: 2, b: ['x'] })).toBe('a: 2 # eins\nb: [x]\n')
})

it('still writes the right values when the file uses anchors', () => {
  const after = { a: ['y'], b: ['x'] }
  expect(parse(applyConfigChanges('a: &l [x]\nb: *l\n', { a: ['x'], b: ['x'] }, after))).toEqual(after)
})
