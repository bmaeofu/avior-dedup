import { flushPromises, mount, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useConfirm } from '../composables/useConfirm'
import { i18n, setLocale } from '../i18n'
import ModuleLayout from '../layouts/ModuleLayout.vue'
import router from '../router'
import { mockFetch } from '../test/fetch'
import { chooseFromMenu } from '../test/menu'
import { mountApp } from '../test/mount'
import type { RunHistoryEntry } from '../types'
import { vuetify } from '../vuetify'
import DedupRunsView from './DedupRunsView.vue'
import SearchMoveRunsView from './SearchMoveRunsView.vue'

const run = (extra: Partial<RunHistoryEntry> = {}): RunHistoryEntry => ({
  id: 4, module: 'dedup', mode: 'f', status: 'completed',
  params: { mode: 'f', source: '/media/a', target: '/media/b', duptype: 'exact', logname: 'x.txt' },
  created_at: '2026-12-28 16:53:38', finished_at: '2026-12-28 16:54:00',
  summary: { groups_found: 42, files_scanned: 1000 }, ...extra,
})
const { current, settle } = useConfirm()
let wrapper: VueWrapper | undefined
async function click(label: string) {
  await wrapper!.find(`button[aria-label="${label}"]`).trigger('click')
  await flushPromises()
}

beforeEach(() => setLocale('de'))
afterEach(() => {
  wrapper?.unmount()
  wrapper = undefined
  vi.unstubAllGlobals()
})

it.each([['/history', '/runs'], ['/searchmove/history', '/searchmove/runs']])('%s leads to %s', async (old, address) => {
  mockFetch({})
  await router.push(old)
  expect(router.currentRoute.value.path).toBe(address)
})

it.each([['/runs/4', '/runs'], ['/searchmove/runs/4', '/searchmove/runs']])('%s marks the tab %s', async (page, tab) => {
  mockFetch({})
  await router.push(page)
  expect(router.currentRoute.value.meta.pageKey).toBe('nav.runDetail')
  wrapper = mount({ components: { ModuleLayout }, template: '<v-app><ModuleLayout /></v-app>' },
    { global: { plugins: [i18n, vuetify, router], stubs: { RouterView: true } } })
  await flushPromises()
  expect(wrapper.findAll('.v-tab--selected').map((t) => t.attributes('href'))).toEqual([tab])
})

it('lists dedup runs with source and result', async () => {
  mockFetch({ 'GET /api/history?module=dedup': { runs: [run()] } })
  ;({ wrapper } = await mountApp(DedupRunsView))
  expect(wrapper.find('a[href="/runs/4"]').exists()).toBe(true)
  expect(wrapper.text()).toContain('/media/a')
  expect(wrapper.text()).toContain('42 Gruppen in 1.000 Dateien')
  expect(wrapper.text()).toContain('Nur suchen')
  expect(wrapper.text()).not.toContain('/media/b')
})

it('shows target and all other parameters when a row is opened', async () => {
  mockFetch({ 'GET /api/history?module=dedup': { runs: [run()] } })
  ;({ wrapper } = await mountApp(DedupRunsView))
  await click('Parameter von Lauf 4 anzeigen')
  expect(wrapper.text()).toContain('/media/b')
  expect(wrapper.text()).toContain('Exakt gleicher Name')
  expect(wrapper.text()).toContain('x.txt')
})

const SEARCH_RUN = {
  'GET /api/history?module=searchmove': {
    runs: [run({ module: 'searchmove', mode: 'test', params: { source: '/a', dest: '/b' }, summary: null })],
  },
  'POST /api/history/4/rerun': { job_id: 'j', run_id: '9' },
}

it('asks before repeating a run in a mode that deletes', async () => {
  const api = mockFetch({ ...SEARCH_RUN })
  ;({ wrapper } = await mountApp(SearchMoveRunsView))
  await click('Lauf 4 wiederholen')
  await chooseFromMenu('Löschen')
  expect(current.value?.title).toBe('Dateien löschen?')
  settle(false)
  await flushPromises()
  expect(api.sent('POST')).toEqual([])
})

it('repeats a run in the chosen mode and opens the new one', async () => {
  const api = mockFetch({ ...SEARCH_RUN })
  const app = await mountApp(SearchMoveRunsView)
  wrapper = app.wrapper
  await click('Lauf 4 wiederholen')
  await chooseFromMenu('Test')
  await vi.waitFor(() => expect(app.router.currentRoute.value.path).toBe('/searchmove/runs/9'))
  expect(api.sent('POST').map((call) => call.body)).toEqual([{ mode: 'test' }])
})
