import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import type { RunHistoryEntry } from '../types'
import AddRatingRunDetailView from './AddRatingRunDetailView.vue'
import AddRatingRunsView from './AddRatingRunsView.vue'
import ScraperResultsView from './ScraperResultsView.vue'

const run = (flags: string[] = ['--recursive']): RunHistoryEntry => ({
  id: 4, module: 'add_rating', mode: 'run', status: 'completed',
  params: { source_dir: '/media/a', output_file: '/media/a/rating_output.txt', flags },
  created_at: '2026-12-28 16:53:38', finished_at: '2026-12-28 16:54:00', summary: null,
})
const LIST = 'GET /api/history?module=add_rating'
const RESULTS = 'GET /api/scraper/results'

const { current, settle } = useConfirm()
let wrapper: VueWrapper
const click = async (label: string) => {
  await wrapper.findAll('button')
    .find((b) => b.text() === label || b.attributes('aria-label') === label)!.trigger('click')
  await flushPromises()
}

beforeEach(() => setLocale('de'))
afterEach(() => {
  wrapper.unmount()
  vi.unstubAllGlobals()
})

it('lists add_rating runs with source, output and flags', async () => {
  mockFetch({ [LIST]: { runs: [run()] } })
  ;({ wrapper } = await mountApp(AddRatingRunsView))
  expect(wrapper.find('a[href="/addrating/runs/4"]').exists()).toBe(true)
  expect(wrapper.text()).toContain('/media/a')
  expect(wrapper.text()).toContain('rating_output.txt')
  expect(wrapper.text()).toContain('Abgeschlossen')
  await click('Parameter von Lauf 4 anzeigen')
  expect(wrapper.text()).toContain('--recursive')
})

it('asks before repeating an add_rating run that removes ratings', async () => {
  const api = mockFetch({ [LIST]: { runs: [run(['--remove-ratings'])] } })
  ;({ wrapper } = await mountApp(AddRatingRunsView))
  await click('Lauf 4 wiederholen')
  expect(current.value?.text).toContain('Bewertungen werden entfernt.')
  settle(false)
  await flushPromises()
  expect(api.sent('POST')).toEqual([])
})

it('shows an add_rating run', async () => {
  mockFetch({ 'GET /api/addrating/runs/4': { run: run(), lines: ['Zeile 1'] } })
  ;({ wrapper } = await mountApp(AddRatingRunDetailView, { path: '/runs/:id', at: '/runs/4' }))
  expect(wrapper.text()).toContain('Lauf 4')
  expect(wrapper.text()).toContain('/media/a/rating_output.txt')
  expect(wrapper.text()).toContain('--recursive')
  expect(wrapper.find('pre').text()).toBe('Zeile 1')
})

it('links every scraper result to its run', async () => {
  mockFetch({ [RESULTS]: { results: [{ run_id: 6, line: 'NFO a' }, { run_id: 7, line: 'NFO b' }] } })
  ;({ wrapper } = await mountApp(ScraperResultsView))
  expect(wrapper.findAll('tbody tr').map((row) => [row.find('a').attributes('href'), row.text()]))
    .toEqual([['/scraper/runs/6', '#6NFO a'], ['/scraper/runs/7', '#7NFO b']])
})

it('says when there are no results yet, and when loading failed', async () => {
  const api = mockFetch({ [RESULTS]: 500 })
  ;({ wrapper } = await mountApp(ScraperResultsView))
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: HTTP 500')
  expect(wrapper.text()).not.toContain('Noch keine Ergebnisse.')
  api.answers[RESULTS] = { results: [] }
  await click('Aktualisieren')
  expect(wrapper.text()).toContain('Noch keine Ergebnisse.')
  expect(wrapper.text()).not.toContain('Laden fehlgeschlagen')
})
