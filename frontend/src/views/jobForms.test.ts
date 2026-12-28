import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Component } from 'vue'
import { setLocale } from '../i18n'
import { useConfirm } from '../composables/useConfirm'
import { mockFetch } from '../test/fetch'
import { chooseFromMenu } from '../test/menu'
import { mountApp } from '../test/mount'
import { mockWebSocket } from '../test/websocket'
import JobView from './JobView.vue'

const DEDUP = {
  'GET /api/config/path_suggestions': { source_paths: ['/media/a'], target_paths: ['/media/dups'] },
  'GET /api/config/ignored_dirs': ['x', 'y'],
  'GET /api/config/semantic_prefixes': ['abc'],
  'GET /api/history?module=dedup': { runs: [] },
  'POST /api/jobs': { job_id: 'j', run_id: '7' },
}

const { current, settle } = useConfirm()
let wrapper: VueWrapper
/** Names are matched in the old and the new wording of the forms. */
const button = (name: RegExp) =>
  wrapper.findAll('button').find((b) => name.test(b.text() || (b.attributes('aria-label') ?? '')))!
function field(label: RegExp, input = 'input') {
  const found = wrapper.findAll('.v-input').find((entry) => entry.findAll('label').some((l) => label.test(l.text())))
  if (!found) throw new Error(`no field ${label}`)
  return found.find<HTMLInputElement>(input)
}
async function press(name: RegExp) {
  await button(name).trigger('click')
  await flushPromises()
}
async function show(view: Component) {
  const app = await mountApp(view)
  wrapper = app.wrapper
  return app.router
}
async function checkEverything() {
  // twice: an option may only become available through another one
  for (let round = 0; round < 2; round++) {
    for (const box of wrapper.findAll<HTMLInputElement>('input[type="checkbox"]')) {
      if (!box.element.checked && !box.element.disabled) await box.setValue(true)
    }
  }
}

beforeEach(() => {
  setLocale('de')
  sessionStorage.clear()
  mockWebSocket()
})
afterEach(() => {
  wrapper.unmount()
  vi.unstubAllGlobals()
})

// --- dedup: what the server receives ---

const SOURCE = /^(Source|Quelle)$/
const TARGET = /^(Target|Ziel)$/
const START = /^(Start Scan|Suche starten|Verschieben starten)$/
async function fillDedup() {
  await field(SOURCE).setValue('/media/a')
  await field(TARGET).setValue('/media/b')
}

const DEDUP_DEFAULTS = {
  mode: 'f', source: '/media/a', target: '/media/b', ignored_directories: ['x', 'y'],
  logname: 'dedup_log.txt', duptype: 'case', error_target: null, novideo_target: null,
  max_errors_when_mc: 3, max_duration_diff_longer: 600, max_duration_diff_shorter: 240,
  selection_priorities: ['multichannel', 'resolution', 'fewer_errors', 'log_include', 'year_match',
    'series_marker_completeness', 'closest_duration', 'recording_date'],
  keep_resolution_audio_variants: false, semantic_prefixes: [], remove_episode_nos: false,
  remove_spaces: false, replace_underscores: false, remove_non_episode_parens: false,
  require_identical_nfo_year: false, require_identical_txt_year: false,
  require_videoduration_match: false, discard_groups_with_distinct_episodes: false,
}

it('dedup sends its defaults', async () => {
  const api = mockFetch({ ...DEDUP })
  await show(JobView)
  await fillDedup()
  await press(START)
  expect(api.sent('POST').map((call) => call.body)).toEqual([DEDUP_DEFAULTS])
})

it('dedup sends every changed field', async () => {
  const api = mockFetch({ ...DEDUP })
  await show(JobView)
  await fillDedup()
  await press(/^(Move|Verschieben)$/)
  await field(/^(Duplicate type|Art der Duplikate)$/).trigger('mousedown')
  await chooseFromMenu(/^Semanti(c|sch)$/)
  await field(/^(Log filename|Name der Log-Datei)$/).setValue('l.txt')
  await field(/^(Max errors|Erlaubte Fehler)/).setValue('1')
  await field(/^(Max duration \+diff|Höchstens länger)/).setValue('2')
  await field(/^(Max duration -diff|Höchstens kürzer)/).setValue('4')
  await field(/^(Error target|Ziel für fehlerhafte)/).setValue('/media/e')
  await field(/^(No-video target|Ziel für Dateien ohne)/).setValue('/media/n')
  await press(/^(Multichannel|Mehrkanalton) nach unten verschieben$/)
  await field(/^(Semantic prefixes|Semantische Präfixe)/).setValue('p1')
  await field(/^(Semantic prefixes|Semantische Präfixe)/).trigger('keydown', { key: 'Enter' })
  await checkEverything()
  await press(START)
  settle(true)
  await flushPromises()
  expect(api.sent('POST').map((call) => call.body)).toEqual([{
    mode: 'm', source: '/media/a', target: '/media/b', ignored_directories: ['x', 'y'],
    logname: 'l.txt', duptype: 'semantic', error_target: '/media/e', novideo_target: '/media/n',
    max_errors_when_mc: 1, max_duration_diff_longer: 2, max_duration_diff_shorter: 4,
    selection_priorities: ['resolution', 'multichannel', 'fewer_errors', 'log_include', 'year_match',
      'series_marker_completeness', 'closest_duration', 'recording_date'],
    keep_resolution_audio_variants: true, semantic_prefixes: ['p1'], remove_episode_nos: true,
    remove_spaces: true, replace_underscores: true, remove_non_episode_parens: true,
    require_identical_nfo_year: true, require_identical_txt_year: true,
    require_videoduration_match: true, discard_groups_with_distinct_episodes: true,
  }])
})

it('dedup drops distinct episodes when episode numbers are kept', async () => {
  const api = mockFetch({ ...DEDUP })
  await show(JobView)
  await fillDedup()
  const numbers = /^(Remove episode numbers|Episodennummern entfernen)$/
  const distinct = /^(Discard groups with distinct|Gruppen mit verschiedenen)/
  await field(numbers).setValue(true)
  await field(distinct).setValue(true)
  await field(numbers).setValue(false)
  expect(field(distinct).attributes('disabled')).toBeDefined()
  await press(START)
  expect(api.sent('POST')[0].body).toEqual(DEDUP_DEFAULTS)
})

// --- dedup: behaviour ---

it('dedup opens the page of the new run, once', async () => {
  const api = mockFetch({ ...DEDUP })
  const router = await show(JobView)
  await fillDedup()
  const start = button(START).element as HTMLButtonElement
  start.click()
  start.click()
  await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/runs/7'))
  expect(api.sent('POST')).toHaveLength(1)
})

it('dedup names the action, asks before moving and sends nothing when declined', async () => {
  const api = mockFetch({ ...DEDUP })
  await show(JobView)
  await fillDedup()
  expect(button(/^Suche starten$/)).toBeDefined()
  await press(/^Verschieben$/)
  expect(button(/^Verschieben starten$/).classes()).toContain('bg-warning')
  await press(START)
  expect(current.value?.title).toBe('Dateien verschieben?')
  settle(false)
  await flushPromises()
  expect(api.sent('POST')).toEqual([])
  expect(field(SOURCE).element.value).toBe('/media/a')
})

it('dedup keeps all entries and names the reason when the start fails', async () => {
  mockFetch({
    ...DEDUP,
    'POST /api/jobs': () => new Response(JSON.stringify({
      detail: [{ loc: ['body', 'logname'], msg: 'Field required' }],
    }), { status: 422 }),
  })
  await show(JobView)
  await fillDedup()
  await press(START)
  expect(wrapper.text()).toContain('Der Lauf konnte nicht gestartet werden: logname: Field required')
  expect(field(TARGET).element.value).toBe('/media/b')
})

it('dedup names the fields that are not filled in', async () => {
  const api = mockFetch({ ...DEDUP })
  await show(JobView)
  await field(/^Erlaubte Fehler/).setValue('')
  await field(/^Höchstens länger/).setValue('1.5')
  await press(START)
  expect(api.sent('POST')).toEqual([])
  expect(wrapper.text()).toContain('Bitte eine Quelle angeben.')
  expect(wrapper.text()).toContain('Bitte ein Ziel angeben.')
  expect(wrapper.text().match(/Bitte eine ganze Zahl ab 0 angeben\./g)).toHaveLength(2)
  await fillDedup()
  expect(wrapper.text()).not.toContain('Bitte eine Quelle angeben.')
  await field(/^Erlaubte Fehler/).setValue('0')
  await field(/^Höchstens länger/).setValue('5')
  await press(START)
  expect(api.sent('POST')[0].body).toEqual({
    ...DEDUP_DEFAULTS, max_errors_when_mc: 0, max_duration_diff_longer: 5,
  })
})

it('dedup waits for the ignored directories and says when they cannot be read', async () => {
  let answer!: (body: unknown) => void
  const api = mockFetch({
    ...DEDUP, 'GET /api/config/ignored_dirs': () => new Promise((resolve) => { answer = resolve }),
  })
  await show(JobView)
  await fillDedup()
  await press(START)
  expect(api.sent('POST')).toEqual([])
  answer(500)
  await flushPromises()
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: HTTP 500')
  expect(wrapper.text()).toContain('Ein Lauf würde kein Verzeichnis überspringen.')
  api.answers['GET /api/config/ignored_dirs'] = ['x', 'y']
  await press(/^Erneut laden$/)
  await press(START)
  expect(api.sent('POST')[0].body).toEqual(DEDUP_DEFAULTS)
})

it('dedup points to a run that is still working', async () => {
  const entry = { id: 12, module: 'dedup', mode: 'm', status: 'running', params: {}, created_at: '', finished_at: null, summary: null }
  mockFetch({ ...DEDUP, 'GET /api/history?module=dedup': { runs: [entry, { ...entry, id: 11, status: 'completed' }] } })
  await show(JobView)
  expect(wrapper.text()).toContain('Lauf 12 arbeitet noch.')
  expect(wrapper.find('a[href="/runs/12"]').exists()).toBe(true)
  expect(wrapper.find('a[href="/runs/11"]').exists()).toBe(false)
})

it('dedup offers the folder picker for every folder', async () => {
  mockFetch({ ...DEDUP })
  await show(JobView)
  expect(wrapper.findAll('button[aria-label="Ordner auswählen"]')).toHaveLength(4)
})

it('dedup moves a priority to the edges only', async () => {
  mockFetch({ ...DEDUP })
  await show(JobView)
  expect(button(/^Mehrkanalton nach oben verschieben$/).attributes('disabled')).toBeDefined()
  expect(button(/^Aufnahmedatum nach unten verschieben$/).attributes('disabled')).toBeDefined()
})
