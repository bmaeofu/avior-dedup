import { afterEach, expect, it } from 'vitest'
import { mountApp } from '../test/mount'
import { setLocale } from '../i18n'
import type { RunHistoryEntry } from '../types'
import { useJobRunFields } from './useJobRunFields'

const run = (extra: Partial<RunHistoryEntry>): RunHistoryEntry => ({
  id: 4, module: 'dedup', mode: 'f', status: 'completed', params: {},
  created_at: '', finished_at: null, summary: null, ...extra,
})
async function fields(module: 'dedup' | 'searchmove') {
  let result!: ReturnType<typeof useJobRunFields>
  const { wrapper } = await mountApp({ setup() { result = useJobRunFields(module); return () => null } })
  wrapper.unmount()
  return result
}
afterEach(() => setLocale('de'))

it('names parameters in the selected language and keeps unknown ones', async () => {
  const { primary, further } = await fields('dedup')
  const entry = run({
    params: {
      mode: 'f', source: '/a', target: '/b', duptype: 'semantic', remove_spaces: true, replace_underscores: false,
      error_target: null, ignored_directories: [], max_duration_diff_longer: 1600,
      selection_priorities: ['resolution', 'new_one'], new_option: 'x',
    },
  })
  setLocale('de')
  expect(primary(entry).map((d) => d.value)).toEqual(['Nur suchen', '/a', '/b'])
  const german = further(entry)
  expect(german.map((d) => d.value)).toEqual(['Semantisch', 'Ja', '1.600', 'Auflösung › new_one', 'x'])
  expect(german.at(-1)!.label).toBe('new_option')
  setLocale('en')
  expect(primary(entry)[0]).toEqual({ label: 'Mode', value: 'Find only' })
  expect(further(entry).map((d) => d.value)).toEqual(['Semantic', 'Yes', '1,600', 'Resolution › new_one', 'x'])
})

it('describes results and failures', async () => {
  setLocale('de')
  const dedup = await fields('dedup')
  expect(dedup.resultText(run({ summary: { groups_found: 1, files_scanned: 1234 } }))).toBe('1 Gruppe in 1.234 Dateien')
  expect(dedup.resultText(run({ summary: { groups_found: 42, files_scanned: 1234 } }))).toBe('42 Gruppen in 1.234 Dateien')
  expect(dedup.resultText(run({ summary: { error: 'boom' } }))).toBe('boom')
  expect(dedup.resultText(run({}))).toBe('')
  const search = await fields('searchmove')
  expect(search.resultText(run({ summary: { files_matched: 0, files_scanned: 3 } }))).toBe('0 Treffer in 3 Dateien')
})
