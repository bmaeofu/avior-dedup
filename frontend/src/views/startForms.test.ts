import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Component } from 'vue'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import AddRatingView from './AddRatingView.vue'
import ScraperView from './ScraperView.vue'

const INFO = { movie_nfo_lib: '1.0.0', llm: { models: [{ name: 'm1', ollama: false }], error: null } }
const RATING = {
  'GET /api/selection/settings/add_rating': {
    switches: { '--use-plot-similarity': true }, numbers: { '--max-days': '0' },
  },
  'GET /api/addrating/info': INFO,
  'GET /api/addrating/source-dirs': { dirs: [{ id: 1, path: '/media/a' }] },
  'POST /api/addrating/jobs': { job_id: '7' },
}
const SCRAPER = {
  'GET /api/selection/settings/rescrape': {
    switches: { '--use-plot-similarity': true, '--skip-series': true }, numbers: { '--low-score-threshold': '12' },
  },
  'GET /api/scraper/info': INFO,
  'GET /api/scraper/source-dirs': { dirs: [{ id: 1, path: '/media/a' }] },
  'GET /api/scraper/ignored-dirs': { dirs: ['x', 'y'] },
  'POST /api/scraper/jobs': { job_id: '7' },
}

const { current, settle } = useConfirm()
let wrapper: VueWrapper
const button = (text: string) => wrapper.findAll('button').find((b) => b.text() === text)!
/** The input whose field shows this label (or a label starting with it). */
function field(label: string) {
  const found = wrapper.findAll('.v-input').find((input) =>
    input.findAll('label').some((l) => l.text().startsWith(label)))
  if (!found) throw new Error(`no field ${label}`)
  return found.find('input')
}
async function show(view: Component) {
  const app = await mountApp(view)
  wrapper = app.wrapper
  return app.router
}
async function start() {
  await button('Lauf starten').trigger('click')
  await flushPromises()
}

beforeEach(() => setLocale('de'))
afterEach(() => {
  wrapper.unmount()
  vi.unstubAllGlobals()
})

// --- what the server receives ---

it('add_rating sends its defaults', async () => {
  const api = mockFetch({ ...RATING })
  await show(AddRatingView)
  await start()
  expect(api.sent('POST').map((call) => call.body)).toEqual([{
    source_dir: '/media/a',
    output_file: 'rating_output.txt',
    flags: [
      '--print-score', '--use-plot-similarity', '--write-plot-comparison-data',
      '--max-days', '0', '--max-days-plot', '60', '--low-score-threshold', '12',
      '--year-diff-threshold', '2', '--plot-min-words', '10', '--plot-llm-threshold', '0.8',
      '--llm-candidate-min-score', '3',
    ],
  }])
})

it('scraper sends its defaults', async () => {
  const api = mockFetch({ ...SCRAPER })
  await show(ScraperView)
  await start()
  expect(api.sent('POST').map((call) => call.body)).toEqual([{
    source_dir: '/media/a',
    output_file: 'scraper_output.txt',
    flags: [
      '--skip-series', '--use-plot-similarity', '--exclude-failed=60', '--runtime-upper-pct=10',
      '--runtime-lower-pct-short=30', '--runtime-lower-pct-mid=20', '--runtime-lower-pct-long=15',
      '--low-score-threshold=12', '--plot-llm-threshold=0.8', '--ignored-dirs=x,y',
    ],
  }])
})

async function changeEverything() {
  // twice: an option may only become available through another one
  for (let round = 0; round < 2; round++) {
    for (const box of wrapper.findAll<HTMLInputElement>('input[type="checkbox"]')) {
      if (!box.element.checked && !box.element.disabled) await box.setValue(true)
    }
  }
  await field('Weitere Flags').setValue('  --a   b ')
  await field('Output-Dateiname').setValue(' o.txt ')
}

it('scraper sends every option, extra flags and the output name', async () => {
  const api = mockFetch({ ...SCRAPER })
  await show(ScraperView)
  await changeEverything()
  await start()
  expect(api.sent('POST')[0].body).toEqual({
    source_dir: '/media/a',
    output_file: 'o.txt',
    flags: [
      '--recursive', '--skip-series', '--scan-all', '--use-plot-similarity', '--yearless-fallback',
      '--delete-scrapefail-marker', '--report-artwork', '--mark-artwork-problems',
      '--update-missing-artwork', '--use-runtime-to-validate',
      '--exclude-failed=60', '--runtime-upper-pct=10', '--runtime-lower-pct-short=30',
      '--runtime-lower-pct-mid=20', '--runtime-lower-pct-long=15', '--low-score-threshold=12',
      '--plot-llm-threshold=0.8', '--ignored-dirs=x,y', '--a', 'b',
    ],
  })
})

it('add_rating sends every option, extra flags and the output name', async () => {
  const api = mockFetch({ ...RATING })
  await show(AddRatingView)
  await changeEverything()
  await start()
  expect(current.value).not.toBeNull()
  settle(true)
  await flushPromises()
  expect(api.sent('POST')[0].body).toEqual({
    source_dir: '/media/a',
    output_file: 'o.txt',
    flags: [
      '--all-nfo-ok', '--nfostatus-reset', '--print-score', '--print-recognized-meta-data',
      '--print-change-reason', '--use-plot-similarity', '--write-plot-comparison-data',
      '--enable-rescraping', '--update-nfo', '--recursive', '--remove-ratings', '--remove-orphan-md',
      '--yearless-fallback', '--multilevel-query',
      '--max-days', '0', '--max-days-plot', '60', '--low-score-threshold', '12',
      '--year-diff-threshold', '2', '--plot-min-words', '10', '--plot-llm-threshold', '0.8',
      '--llm-candidate-min-score', '3', '--a', 'b',
    ],
  })
})

it('leaves out emptied numbers and falls back to the default output name', async () => {
  const api = mockFetch({ ...RATING })
  await show(AddRatingView)
  await field('Maximales Alter').setValue('')
  await field('Output-Dateiname').setValue(' ')
  await start()
  const body = api.sent('POST')[0].body as { flags: string[]; output_file: string }
  expect(body.flags).not.toContain('--max-days')
  expect(body.flags.slice(3, 5)).toEqual(['--max-days-plot', '60'])
  expect(body.output_file).toBe('rating_output.txt')
})

it('drops the multi-year search when rescraping is switched off', async () => {
  const api = mockFetch({ ...RATING })
  await show(AddRatingView)
  await field('NFO bei Problemen').setValue(true)
  await field('Alte Mehrjahres-Suche').setValue(true)
  await field('NFO bei Problemen').setValue(false)
  expect(field('Alte Mehrjahres-Suche').attributes('disabled')).toBeDefined()
  await start()
  expect((api.sent('POST')[0].body as { flags: string[] }).flags).not.toContain('--multilevel-query')
})

it('does not start without a source', async () => {
  const api = mockFetch({ ...SCRAPER, 'GET /api/scraper/source-dirs': { dirs: [] } })
  await show(ScraperView)
  await start()
  expect(api.sent('POST')).toEqual([])
  expect(wrapper.text()).toContain('Bitte ein Quellverzeichnis angeben.')
})

// --- behaviour of the shared form ---

it('saves only selection options without starting a directory run', async () => {
  const api = mockFetch({ ...RATING, 'PUT /api/selection/settings/add_rating': 204 })
  await show(AddRatingView)
  await field('Bewertungen entfernen').setValue(true)
  await field('Weitere Flags').setValue('--log-file path')
  await field('Plotvergleich per LLM').setValue(false)
  await field('Maximales Alter').setValue('')
  await button('Für Auswahl speichern').trigger('click')
  await flushPromises()
  expect(api.sent('POST')).toEqual([])
  expect(api.sent('PUT').map((call) => call.body)).toEqual([{
    switches: { '--use-plot-similarity': false }, numbers: { '--max-days': '' },
  }])
  expect(wrapper.text()).toContain('Gespeichert')
})

it('restores scraper options, leaving paths and ignored directories out of settings', async () => {
  const options = { switches: { '--use-plot-similarity': false }, numbers: { '--low-score-threshold': '5' } }
  const api = mockFetch({
    ...SCRAPER, 'GET /api/selection/settings/rescrape': options, 'PUT /api/selection/settings/rescrape': 204,
  })
  await show(ScraperView)
  expect(field('Schwellwert').element.value).toBe('5')
  expect(field('Plotvergleich per LLM').element.checked).toBe(false)
  await button('Für Auswahl speichern').trigger('click')
  await flushPromises()
  expect(api.sent('PUT')[0].body).toEqual(options)
  await start()
  expect(api.sent('POST')[0].body).toMatchObject({
    flags: expect.arrayContaining(['--low-score-threshold=5', '--no-use-plot-similarity', '--ignored-dirs=x,y']),
  })
})

it('cannot overwrite settings after a failed load and can retry', async () => {
  const url = 'GET /api/selection/settings/add_rating'
  const api = mockFetch({ ...RATING, [url]: 500 })
  await show(AddRatingView)
  expect(button('Für Auswahl speichern').attributes('disabled')).toBeDefined()
  api.answers[url] = { switches: {}, numbers: { '--max-days': '6' } }
  await button('Erneut laden').trigger('click')
  await flushPromises()
  expect(field('Maximales Alter').element.value).toBe('6')
})

it('asks before a run that removes ratings and sends nothing when declined', async () => {
  const api = mockFetch({ ...RATING })
  await show(AddRatingView)
  await field('Bewertungen entfernen').setValue(true)
  await start()
  expect(current.value?.text).toContain('Bewertungen werden entfernt.')
  settle(false)
  await flushPromises()
  expect(api.sent('POST')).toEqual([])
  expect(field('Bewertungen entfernen').element.checked).toBe(true)
  expect(button('Lauf starten').classes()).not.toContain('v-btn--loading')
})

it('keeps all entries and names the reason when the start fails', async () => {
  const api = mockFetch({ ...SCRAPER, 'POST /api/scraper/jobs': 409 })
  const router = await show(ScraperView)
  await field('Quellverzeichnis').setValue('/media/x')
  await field('Schwellwert').setValue('5')
  await start()
  expect(wrapper.text()).toContain('Der Lauf konnte nicht gestartet werden: HTTP 409')
  expect(field('Quellverzeichnis').element.value).toBe('/media/x')
  expect(field('Schwellwert').element.value).toBe('5')
  expect(router.currentRoute.value.path).toBe('/test')

  api.answers['POST /api/scraper/jobs'] = { job_id: '8' }
  await start()
  await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/scraper/runs/8'))
})

it('starts once on a double click and opens the new run', async () => {
  const api = mockFetch({ ...RATING })
  const router = await show(AddRatingView)
  const element = button('Lauf starten').element as HTMLButtonElement
  element.click()
  element.click()
  await vi.waitFor(() => expect(router.currentRoute.value.path).toBe('/addrating/runs/7'))
  expect(api.sent('POST')).toHaveLength(1)
})

it('does not pull the user back after the form was left', async () => {
  let answer!: (body: unknown) => void
  mockFetch({ ...RATING, 'POST /api/addrating/jobs': () => new Promise((resolve) => { answer = resolve }) })
  const router = await show(AddRatingView)
  await start()
  await router.push('/other')
  answer({ job_id: '7' })
  await flushPromises()
  await new Promise((resolve) => setTimeout(resolve, 20))
  expect(router.currentRoute.value.path).toBe('/other')
})

it('waits for the ignored directories before a run can start', async () => {
  let answer!: (body: unknown) => void
  const api = mockFetch({
    ...SCRAPER, 'GET /api/scraper/ignored-dirs': () => new Promise((resolve) => { answer = resolve }),
  })
  await show(ScraperView)
  await start()
  expect(api.sent('POST')).toEqual([])
  answer({ dirs: ['x'] })
  await flushPromises()
  await start()
  expect((api.sent('POST')[0].body as { flags: string[] }).flags).toContain('--ignored-dirs=x')
})

it('says when the ignored directories cannot be read', async () => {
  const api = mockFetch({ ...SCRAPER, 'GET /api/scraper/ignored-dirs': 500 })
  await show(ScraperView)
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: HTTP 500')
  expect(wrapper.text()).toContain('Ein Lauf würde kein Verzeichnis überspringen.')
  api.answers['GET /api/scraper/ignored-dirs'] = { dirs: ['x'] }
  await button('Erneut laden').trigger('click')
  await flushPromises()
  expect(wrapper.text()).not.toContain('Laden fehlgeschlagen')
  await start()
  expect((api.sent('POST')[0].body as { flags: string[] }).flags).toContain('--ignored-dirs=x')
})

it('names library and models, and follows the language', async () => {
  mockFetch({ ...SCRAPER })
  await show(ScraperView)
  expect(wrapper.text()).toContain('movie_nfo_lib 1.0.0')
  setLocale('en')
  await flushPromises()
  expect(button('Start run')).toBeDefined()
  expect(field('Search subfolders').element.checked).toBe(false)
})

it.each([
  ['add_rating', AddRatingView, RATING],
  ['scraper', ScraperView, SCRAPER],
])('%s switches the plot comparison off explicitly', async (_name, view, answers) => {
  // both programs compare plots unless they are told not to
  const api = mockFetch({ ...answers })
  await show(view)
  await field('Plotvergleich per LLM').setValue(false)
  await start()
  const { flags } = api.sent('POST')[0].body as { flags: string[] }
  expect(flags).toContain('--no-use-plot-similarity')
  expect(flags).not.toContain('--use-plot-similarity')
})

// --- language models in the header ---

const model = (name: string, ollama = false) => ({ name, ollama })
it.each([
  ['de', { models: [model('d2'), model('d1')], error: null }, 'Sprachmodell: d2 · Ersatz: d1'],
  ['de', { models: [model('d2')], error: null }, 'Sprachmodell: d2'],
  ['de', { models: [model('d2'), model('d1'), model('llama3', true)], error: null }, 'Sprachmodell: d2 · Ersatz: d1, llama3 (Ollama)'],
  ['de', { models: [], error: null }, 'Kein Sprachmodell eingerichtet'],
  ['de', { models: [], error: 'URL fehlt' }, 'Sprachmodell falsch eingerichtet: URL fehlt'],
  ['de', { models: [model('d2')], error: 'URL fehlt' }, 'Sprachmodell: d2 · Übersprungen: URL fehlt'],
  ['en', { models: [model('d2'), model('d1')], error: null }, 'Language model: d2 · Fallback: d1'],
] as const)('names the language models (%s, %#)', async (locale, llm, text) => {
  setLocale(locale)
  mockFetch({
    ...RATING, ...SCRAPER,
    'GET /api/addrating/info': { movie_nfo_lib: '1.0.0', llm },
    'GET /api/scraper/info': { movie_nfo_lib: '1.0.0', llm },
  })
  for (const view of [AddRatingView, ScraperView]) {
    wrapper?.unmount()
    await show(view)
    const line = wrapper.findAll('.text-caption').find((e) => e.text().startsWith('movie_nfo_lib'))!
    expect(line.text().replace(/\s+/g, ' ')).toBe(`movie_nfo_lib 1.0.0 · ${text}`)
  }
})

it('names the options for directory runs once instead of at every option', async () => {
  mockFetch({ ...RATING })
  await show(AddRatingView)
  expect(wrapper.text().split('Nur für Verzeichnisläufe')).toHaveLength(2)
  const group = wrapper.findAll('[role=group]').find((g) => g.text().startsWith('Nur für Verzeichnisläufe'))!
  expect(group.text()).toContain('Bewertungen entfernen')
  expect(group.text()).not.toContain('Plotvergleich per LLM')
})
