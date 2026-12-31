import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Router } from 'vue-router'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import type { RunHistoryEntry } from '../types'
import RunList from './RunList.vue'

const run = (over: Partial<RunHistoryEntry> = {}): RunHistoryEntry => ({
  id: 4, module: 'scraper', mode: 'run', status: 'completed',
  params: { source_dir: '/media/a', flags: ['--recursive'] },
  created_at: '2026-12-28 16:53:38', finished_at: '2026-12-28 16:54:00', summary: null, ...over,
})
const props = {
  module: 'scraper',
  columns: [{ key: 'source', title: 'Quelle', value: (r: RunHistoryEntry) => String(r.params.source_dir ?? '') }],
  details: (r: RunHistoryEntry) => [{ label: 'Flags', value: String(r.params.flags ?? '') }],
}
const { current, settle } = useConfirm()

let wrapper: VueWrapper
let router: Router
const list = (runs: RunHistoryEntry[]) => ({ 'GET /api/history?module=scraper': { runs } })
const button = (name: string) => [...document.querySelectorAll<HTMLElement>('button, .v-list-item')]
  .find((b) => b.textContent?.trim() === name || b.getAttribute('aria-label') === name)!
async function show(over: Record<string, unknown> = {}) {
  ;({ wrapper, router } = await mountApp(RunList, { props: { ...props, ...over } }))
}
const arrivedAt = (path: string) =>
  vi.waitFor(() => expect(router.currentRoute.value.path).toBe(path))
async function click(name: string) {
  button(name).click()
  await flushPromises()
}

beforeEach(() => setLocale('de'))
afterEach(() => {
  settle(false)
  wrapper.unmount()
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

it('shows a run with status, time and module columns', async () => {
  mockFetch(list([run()]))
  await show()
  for (const text of ['#4', 'Abgeschlossen', '28.12.2026, 16:53:38', 'Quelle', '/media/a']) {
    expect(wrapper.text()).toContain(text)
  }
  expect(wrapper.find('a').attributes('href')).toBe('/scraper/runs/4')
})

it('opens a run by its row', async () => {
  mockFetch(list([run()]))
  await show()
  await wrapper.find('tbody tr').trigger('click')
  await flushPromises()
  await arrivedAt('/scraper/runs/4')
})

it('expands the parameters of one run without leaving the list', async () => {
  mockFetch(list([run()]))
  await show()
  expect(wrapper.text()).not.toContain('--recursive')
  await click('Parameter von Lauf 4 anzeigen')
  expect(wrapper.text()).toContain('--recursive')
  expect(router.currentRoute.value.path).toBe('/test')
})

it('repeats a run and opens the new one', async () => {
  const api = mockFetch({ ...list([run()]), 'POST /api/history/4/rerun': { job_id: '9', run_id: '9' } })
  await show()
  await click('Lauf 4 wiederholen')
  expect(api.sent('POST').map((call) => call.body)).toEqual([{}])
  await arrivedAt('/scraper/runs/9')
})

it('names the reason when a run cannot be repeated', async () => {
  mockFetch({ ...list([run()]), 'POST /api/history/4/rerun': 409 })
  await show()
  await click('Lauf 4 wiederholen')
  expect(wrapper.text()).toContain('Der Lauf konnte nicht wiederholt werden: HTTP 409')
})

it('sends the chosen mode, asking first when it changes files', async () => {
  const api = mockFetch({
    'GET /api/history?module=dedup': { runs: [run({ module: 'dedup', mode: 'f' })] },
    'POST /api/history/4/rerun': { job_id: 'x', run_id: '9' },
  })
  await show({
    module: 'dedup',
    repeatModes: [{ title: 'Nur suchen', value: 'f' }, { title: 'Verschieben', value: 'm' }],
  })
  await click('Lauf 4 wiederholen')
  await click('Verschieben')
  expect(current.value!.title).toBe('Dateien verschieben?')
  settle(false)
  await flushPromises()
  expect(api.sent('POST')).toEqual([])

  await click('Lauf 4 wiederholen')
  await click('Nur suchen')
  expect(api.sent('POST').map((call) => call.body)).toEqual([{ mode: 'f' }])
  await arrivedAt('/runs/9')
})

it('cannot repeat a running run or clear a list without finished runs', async () => {
  mockFetch(list([run({ status: 'running', finished_at: null })]))
  await show()
  expect(button('Lauf 4 wiederholen').hasAttribute('disabled')).toBe(true)
  expect(button('Verlauf löschen').hasAttribute('disabled')).toBe(true)
})

it('clears the history only after a question', async () => {
  const api = mockFetch({ ...list([run()]), 'DELETE /api/history?module=scraper': { deleted: 1 } })
  await show({ clearHint: 'Auch die Ergebnisse.' })
  await click('Verlauf löschen')
  expect(current.value).toMatchObject({ danger: true })
  expect(current.value!.text).toContain('Laufende bleiben stehen')
  expect(current.value!.text).toContain('Auch die Ergebnisse.')
  settle(false)
  await flushPromises()
  expect(api.sent('DELETE')).toEqual([])

  await click('Verlauf löschen')
  Object.assign(api.answers, list([]))
  settle(true)
  await flushPromises()
  expect(api.sent('DELETE')).toHaveLength(1)
  expect(wrapper.text()).toContain('Noch keine Läufe.')
})

it('polls only while a run is active', async () => {
  vi.useFakeTimers()
  const api = mockFetch(list([run({ status: 'running' })]))
  await show()
  expect(api.calls).toHaveLength(1)
  Object.assign(api.answers, list([run()]))
  await vi.advanceTimersByTimeAsync(5000)
  expect(api.calls).toHaveLength(2)
  expect(wrapper.text()).toContain('Abgeschlossen')
  await vi.advanceTimersByTimeAsync(20000)
  expect(api.calls).toHaveLength(2)
})

it('keeps the list when a refresh fails', async () => {
  const api = mockFetch(list([run()]))
  await show()
  api.answers['GET /api/history?module=scraper'] = 500
  await click('Aktualisieren')
  expect(wrapper.text()).toContain('Die Läufe konnten nicht geladen werden: HTTP 500')
  expect(wrapper.text()).toContain('/media/a')
})

it('does not pull the user back after the list was left', async () => {
  let answer!: (body: unknown) => void
  mockFetch({
    ...list([run()]),
    'POST /api/history/4/rerun': () => new Promise((resolve) => { answer = resolve }),
  })
  await show()
  await click('Lauf 4 wiederholen')
  await router.push('/other')
  answer({ job_id: '9', run_id: '9' })
  await flushPromises()
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(router.currentRoute.value.path).toBe('/other')
})

it('ignores a refresh that was answered before the history was cleared', async () => {
  let answer!: (body: unknown) => void
  const api = mockFetch({ ...list([run()]), 'DELETE /api/history?module=scraper': { deleted: 1 } })
  await show()
  api.answers['GET /api/history?module=scraper'] = () => new Promise((resolve) => { answer = resolve })
  await click('Aktualisieren')
  const oldAnswer = answer
  await click('Verlauf löschen')
  Object.assign(api.answers, list([]))
  settle(true)
  await flushPromises()
  oldAnswer({ runs: [run()] })
  await flushPromises()
  expect(wrapper.text()).toContain('Noch keine Läufe.')
})

it('leads from an empty list to the start form', async () => {
  mockFetch({ ...list([]) })
  await show()
  expect(wrapper.find('a[href="/scraper"]').text()).toBe('Neuer Lauf')
})
