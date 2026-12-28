import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import ActiveRunNotice from '../components/ActiveRunNotice.vue'
import { useConfirm } from '../composables/useConfirm'
import { useTranscodedFields } from '../composables/useTranscodedFields'
import { i18n, setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import { mockWebSocket } from '../test/websocket'
import type { RunHistoryEntry } from '../types'
import MoveTranscodedRunDetailView from './MoveTranscodedRunDetailView.vue'
import MoveTranscodedRunsView from './MoveTranscodedRunsView.vue'

const run = (mode: string, extra: Partial<RunHistoryEntry> = {}): RunHistoryEntry => ({
  id: 4, module: 'move_transcoded', mode, status: 'completed',
  params: { kind: mode, only: null, undo_file: null, targets: null, retry_run: null, flags: [] },
  created_at: '2026-12-28 16:53:38', finished_at: '2026-12-28 16:54:00', summary: null, ...extra,
})
const LIST = 'GET /api/history?module=move_transcoded'
const KINDS = ['scan', 'apply', 'undo', 'merge_check', 'merge_apply', 'collapse_check', 'collapse_apply',
  'single_movie_check', 'single_movie_apply', 'reclassify_audit', 'reclassify_apply', 'reclassify_retry',
  'reclassify_undo']

const { current, settle } = useConfirm()
let wrapper: VueWrapper
const button = (label: string) => wrapper.findAll('button')
  .find((b) => b.text() === label || b.attributes('aria-label') === label)
async function click(label: string) {
  await button(label)!.trigger('click')
  await flushPromises()
}

beforeEach(() => {
  setLocale('de')
  mockWebSocket()
})
afterEach(() => {
  wrapper?.unmount()
  vi.unstubAllGlobals()
})

it('lists runs with their action instead of a source', async () => {
  mockFetch({ [LIST]: { runs: [run('merge_apply')] } })
  ;({ wrapper } = await mountApp(MoveTranscodedRunsView))
  expect(wrapper.find('a[href="/movetranscoded/runs/4"]').exists()).toBe(true)
  expect(wrapper.text()).toContain('Aktion')
  expect(wrapper.text()).toContain('Merge anwenden')
  expect(wrapper.text()).not.toContain('Quelle')
  setLocale('en')
  await flushPromises()
  expect(wrapper.text()).toContain('Apply merge')
})

it('has a name for every kind of run', async () => {
  let names!: ReturnType<typeof useTranscodedFields>
  ;({ wrapper } = await mountApp({ setup() { names = useTranscodedFields(); return () => null } }))
  for (const locale of ['de', 'en'] as const) {
    setLocale(locale)
    const shown = KINDS.map((kind) => names.kindName(kind))
    expect(shown.filter((name) => name.includes('_') || KINDS.includes(name))).toEqual([])
    expect(new Set(shown).size).toBe(KINDS.length)
    for (const kind of KINDS) expect(i18n.global.te(`transcoded.kind.${kind}`, locale)).toBe(true)
  }
  expect(names.kindName('new_kind')).toBe('new_kind')
})

it('shows groups, undo file, targets and flags of a run', async () => {
  mockFetch({
    'GET /api/movetranscoded/runs/4': {
      run: run('single_movie_apply', {
        params: {
          kind: 'single_movie_apply', only: 'Tatort', undo_file: '/state/undo_001.txt', retry_run: '12',
          targets: { 'KrimiHD/a': 'Tatort', 'DokHD/b': 'Terra X' }, flags: ['--single-movie-dirs', '--apply'],
        },
      }),
      lines: ['Zeile 1'],
    },
  })
  ;({ wrapper } = await mountApp(MoveTranscodedRunDetailView, { path: '/runs/:id', at: '/runs/4' }))
  const text = wrapper.text()
  for (const part of ['Einzel-Film-Ordner zusammenfassen', 'Tatort', '/state/undo_001.txt', '12',
    'KrimiHD/a → Tatort', 'DokHD/b → Terra X', '--single-movie-dirs --apply', 'Zeile 1', '28.12.2026, 16:54:00']) {
    expect(text).toContain(part)
  }
  expect(button('Wiederholen')).toBeDefined()
})

it('leaves out parameters a run does not have', async () => {
  mockFetch({ [LIST]: { runs: [run('scan')] } })
  ;({ wrapper } = await mountApp(MoveTranscodedRunsView))
  expect(wrapper.text()).toContain('Scan')
  expect(wrapper.text()).not.toContain('Undo-Datei')
  expect(wrapper.text()).not.toContain('null')
})

it('repeats a scan right away and asks before an apply', async () => {
  const api = mockFetch({
    [LIST]: { runs: [run('scan'), run('apply', { id: 5 })] },
    'POST /api/history/4/rerun': { job_id: '6', run_id: '6' },
  })
  const app = await mountApp(MoveTranscodedRunsView)
  wrapper = app.wrapper
  await click('Lauf 5 wiederholen')
  expect(current.value?.details).toContainEqual({ label: 'Aktion', value: 'Plan anwenden' })
  settle(false)
  await flushPromises()
  expect(api.sent('POST')).toEqual([])
  await click('Lauf 4 wiederholen')
  await vi.waitFor(() => expect(app.router.currentRoute.value.path).toBe('/movetranscoded/runs/6'))
})

it('clears the history of this module', async () => {
  const api = mockFetch({ [LIST]: { runs: [run('scan')] }, 'DELETE /api/history?module=move_transcoded': 204 })
  ;({ wrapper } = await mountApp(MoveTranscodedRunsView))
  await click('Verlauf löschen')
  settle(true)
  await flushPromises()
  expect(api.sent('DELETE')).toHaveLength(1)
})

it('says that only one run of this module works at a time', async () => {
  mockFetch({ [LIST]: { runs: [run('scan', { status: 'running' })] } })
  ;({ wrapper } = await mountApp(ActiveRunNotice, { props: { module: 'move_transcoded' } }))
  expect(wrapper.find('a[href="/movetranscoded/runs/4"]').exists()).toBe(true)
  expect(wrapper.text()).toContain('Ein weiterer Lauf dieses Moduls startet erst, wenn dieser beendet ist.')
  expect(wrapper.text()).not.toContain('gleichzeitig')
})
