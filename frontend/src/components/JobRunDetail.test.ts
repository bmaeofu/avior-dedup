import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { chooseFromMenu } from '../test/menu'
import { mountApp } from '../test/mount'
import { mockWebSocket, type FakeWebSocket } from '../test/websocket'
import type { RunHistoryEntry } from '../types'
import JobRunDetail from './JobRunDetail.vue'

const run = (status: string, extra: Partial<RunHistoryEntry> = {}): RunHistoryEntry => ({
  id: 4, module: 'dedup', mode: 'f', status, params: { source: '/a', target: '/b', remove_spaces: true },
  created_at: '2026-12-28 16:53:38', finished_at: status === 'running' ? null : '2026-12-28 16:54:00',
  summary: null, ...extra,
})
const RUN = 'GET /api/history/4'
const PROGRESS = {
  phase: 'planning', current_file: null, current_dir: null, dirs_completed: 2, dirs_total: 2, files_scanned: 1234,
  groups_found: 10, files_planned: 50, files_moved: 0, total_files_to_move: 100, probe_done: 0, probe_total: 0,
}
const SUMMARY = {
  files_scanned: 1234, groups_found: 2, action_counts: { KEEP: 1, NEW_KIND: 3 },
  action_sizes: { KEEP: 1024, NEW_KIND: 3072 }, log_path: '/b/dedup_log.txt',
}

const { current, settle } = useConfirm()
let wrapper: VueWrapper
let sockets: FakeWebSocket[]
const button = (text: string) => wrapper.findAll('button').find((b) => b.text() === text)
async function show(module = 'dedup') {
  const app = await mountApp(JobRunDetail, { props: { module, runId: 4 } })
  wrapper = app.wrapper
  return app.router
}

beforeEach(() => {
  setLocale('de')
  sockets = mockWebSocket()
})
afterEach(() => {
  wrapper.unmount()
  vi.unstubAllGlobals()
})

it('shows progress and cancel while a dedup run works', async () => {
  const api = mockFetch({
    [RUN]: { run: run('running'), job_id: 'j' },
    'GET /api/jobs/j': { state: 'running', progress: PROGRESS },
    'DELETE /api/jobs/j': 204,
  })
  await show()
  expect(wrapper.text()).toContain('Läuft')
  expect(wrapper.text()).toContain('Plan wird erstellt')
  expect(wrapper.text()).toContain('1.234')
  // half of the planning, which covers 50 to 75 percent
  expect(wrapper.find('[role="progressbar"][aria-label]').attributes('aria-valuenow')).toBe('63')
  expect(button('Wiederholen')).toBeUndefined()
  await button('Abbrechen')!.trigger('click')
  await flushPromises()
  expect(api.sent('DELETE')).toHaveLength(1)

  api.answers[RUN] = { run: run('completed', { summary: SUMMARY }), job_id: 'j' }
  sockets[0].send({ state: 'completed', progress: PROGRESS, result: SUMMARY })
  await flushPromises()
  expect(wrapper.text()).toContain('Abgeschlossen')
  expect(wrapper.find('[role="progressbar"][aria-label]').exists()).toBe(false)
  expect(wrapper.text()).toContain('2 Gruppen in 1.234 Dateien')
})

it('shows actions with share and size after a dedup run', async () => {
  mockFetch({ [RUN]: { run: run('completed', { summary: SUMMARY }), job_id: null } })
  await show()
  const rows = wrapper.findAll('tbody tr').map((row) => row.findAll('td').map((cell) => cell.text()))
  expect(rows).toEqual([
    ['Behalten', '1', '25,0 %', '1,0 KB'],
    ['New kind', '3', '75,0 %', '3,0 KB'],
    ['Gesamt', '4', '100,0 %', '4,0 KB'],
  ].map((row) => row.map((cell) => cell.replace(' %', '\u00a0%'))))
  expect(wrapper.text()).toContain('/b/dedup_log.txt')
  expect(wrapper.text()).toContain('keine Dateien verschoben')
})

it('leaves out the size column when a run has no sizes', async () => {
  const { action_sizes: _, ...old } = SUMMARY
  mockFetch({ [RUN]: { run: run('completed', { mode: 'm', summary: old }), job_id: null } })
  await show()
  expect(wrapper.text()).not.toContain('Größe')
  expect(wrapper.text()).not.toContain('0 B')
  expect(wrapper.text()).not.toContain('keine Dateien verschoben')
})

const SEARCH = {
  files_scanned: 9, files_matched: 1, action_counts: { moved: 2, 'error: source not found': 1 }, log_path: '/b/log.txt',
}
const searchRun = (extra: Partial<RunHistoryEntry> = {}) => run('completed', {
  module: 'searchmove', mode: 'move', params: { source: '/a', dest: '/b' }, summary: SEARCH, ...extra,
})

it('shows matches of a search run while the server has them', async () => {
  mockFetch({
    [RUN]: { run: searchRun(), job_id: 'j' },
    'GET /api/searchmove/jobs/j': {
      state: 'completed',
      result: { ...SEARCH, matches: [{ file_path: '/a/x.nfo', matched_expression: 'rating:>7', found_values: '8' }] },
    },
  })
  await show('searchmove')
  expect(wrapper.text()).toContain('/a/x.nfo')
  expect(wrapper.text()).toContain('rating:>7')
  expect(wrapper.text()).toContain('Verschoben')
  expect(wrapper.text()).toContain('Fehler: source not found')
  expect(wrapper.text()).not.toContain('nur noch')
})

it('says where the matches are after a restart', async () => {
  mockFetch({ [RUN]: { run: searchRun(), job_id: null } })
  await show('searchmove')
  expect(wrapper.text()).toContain('Die einzelnen Treffer stehen nur noch in der Trefferliste (results….txt) im Ziel.')
})

it('says when nothing was found', async () => {
  const none = { files_scanned: 9, files_matched: 0, action_counts: {}, log_path: '/b/log.txt' }
  mockFetch({ [RUN]: { run: searchRun({ summary: none }), job_id: null } })
  await show('searchmove')
  expect(wrapper.text()).toContain('0 Treffer in 9 Dateien')
  expect(wrapper.text()).not.toContain('nur noch')
  expect(wrapper.find('table').exists()).toBe(false)
})

it.each([[false, 0], [true, 1]])('asks before repeating a run that moves (answer %s)', async (answer, requests) => {
  const api = mockFetch({
    [RUN]: { run: run('completed', { summary: SUMMARY }), job_id: null },
    'POST /api/history/4/rerun': { job_id: 'k', run_id: '5' },
  })
  const router = await show()
  await button('Wiederholen')!.trigger('click')
  await chooseFromMenu('Verschieben')
  expect(current.value?.title).toBe('Dateien verschieben?')
  settle(answer)
  await flushPromises()
  expect(api.sent('POST').map((call) => call.body)).toEqual(Array(requests).fill({ mode: 'm' }))
  if (answer) await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/runs/5'))
})

it('keeps the page of a cancelled run without a result', async () => {
  mockFetch({
    [RUN]: { run: run('cancelled'), job_id: 'j' },
    'GET /api/jobs/j': { state: 'cancelled', progress: { ...PROGRESS, files_moved: 7 }, result: null },
  })
  await show()
  expect(wrapper.text()).toContain('Abgebrochen')
  expect(wrapper.text()).toContain('/a')
  // how far it came matters: files may have been moved already
  expect(wrapper.text()).toContain('7 / 100')
  expect(wrapper.find('[role="progressbar"][aria-label]').exists()).toBe(false)
  expect(button('Wiederholen')).toBeDefined()
})

it('names the reason of a failed run', async () => {
  mockFetch({ [RUN]: { run: run('failed', { summary: { error: 'Source does not exist: /a' } }), job_id: null } })
  await show()
  expect(wrapper.text()).toContain('Der Lauf ist fehlgeschlagen: Source does not exist: /a')
})

it('explains a run that was interrupted', async () => {
  mockFetch({ [RUN]: { run: run('failed'), job_id: null } })
  await show()
  expect(wrapper.text()).toContain('Der Lauf wurde unterbrochen, zum Beispiel durch einen Neustart des Servers.')
})

it('does not claim that matches are gone while they are loading', async () => {
  let answer!: (body: unknown) => void
  mockFetch({
    [RUN]: { run: run('completed', { module: 'searchmove', mode: 'test', summary: { files_scanned: 9, files_matched: 1 } }), job_id: 'j' },
    'GET /api/searchmove/jobs/j': () => new Promise((resolve) => { answer = resolve }),
  })
  await show('searchmove')
  expect(wrapper.text()).toContain('1 Treffer')
  expect(wrapper.text()).not.toContain('Die einzelnen Treffer stehen nur noch')
  answer({ state: 'completed', result: { files_scanned: 9, files_matched: 1, matches: [{ file_path: '/a.nfo', matched_expression: 'x', found_values: 'y' }] } })
  await flushPromises()
  expect(wrapper.text()).toContain('/a.nfo')
})
