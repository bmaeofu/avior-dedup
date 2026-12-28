import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { parse, stringify } from 'yaml'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import MoveTranscodedConfigView from './MoveTranscodedConfigView.vue'

const CONFIG = '/api/movetranscoded/config'
const DATA: Record<string, unknown> = {
  media_root: '/media', plan_file: '/state/moveplan.txt', log_file: '/state/l.txt', undo_file: '/state/undo.txt',
  source_dirs: { hd720: 'transcoded/HD720' }, active_sources: ['hd720'],
  genres: { krimi: 'KrimiHD', dok: 'DokHD' }, organize_dirs: ['KrimiHD'], flat_series_genres: [], excluded_genres: [],
  pool_min_occurrences: 3, known_series: { Tatort: 'krimi' }, series_genre_overrides: { quarks: 'dok' },
  krimi_series_keywords: ['tatort'], epg_genre_rules: { krimi: ['crime'] },
}
const answer = (data = DATA) => ({ data, yaml: `# Kommentar\n${stringify(data)}` })
const API = { [`GET ${CONFIG}`]: answer(), [`PUT ${CONFIG}`]: { status: 'saved' } }

const { current, settle } = useConfirm()
let wrapper: VueWrapper
const button = (label: string) => wrapper.findAll('button').find((b) => b.text() === label)!
async function press(label: string) {
  await button(label).trigger('click')
  await flushPromises()
}
const field = (key: string) => {
  const found = wrapper.findAll('.v-input').find((i) => i.text().includes(key))
  if (!found) throw new Error(`no field ${key}`)
  return found.find<HTMLInputElement>('input, textarea')
}
async function openAll() {
  for (const title of wrapper.findAll('.v-expansion-panel-title')) await title.trigger('click')
  await flushPromises()
}
const show = async () => {
  const app = await mountApp(MoveTranscodedConfigView)
  wrapper = app.wrapper
  await openAll()
  return app.router
}
const sentYaml = (api: ReturnType<typeof mockFetch>) => (api.sent('PUT')[0].body as { yaml: string }).yaml

beforeEach(() => setLocale('de'))
afterEach(() => {
  if (current.value) settle(false)
  wrapper.unmount()
  vi.unstubAllGlobals()
})

it('saves an edited value and keeps comments and everything else', async () => {
  const api = mockFetch({ ...API })
  await show()
  expect(button('Speichern').attributes('disabled')).toBeDefined()
  await field('media_root').setValue('/neu')
  await press('Speichern')
  expect(sentYaml(api)).toContain('# Kommentar')
  expect(parse(sentYaml(api))).toEqual({ ...DATA, media_root: '/neu' })
})

it('names every setting and keeps its key visible', async () => {
  mockFetch({ ...API })
  await show()
  expect(wrapper.text()).toMatch(/Aktive Quellen.*active_sources/)
  for (const key of ['media_root', 'log_file', 'plan_file', 'undo_file', 'organize_dirs', 'flat_series_genres',
    'excluded_genres', 'pool_min_occurrences', 'known_series', 'series_genre_overrides', 'krimi_series_keywords',
    'dok_series_keywords', 'musik_series_keywords', 'musik_composers', 'epg_genre_rules', 'filename_keyword_rules',
    'title_genre_rules', 'description_genre_rules']) expect(wrapper.text()).toContain(key)
  setLocale('en')
  await flushPromises()
  expect(wrapper.text()).toMatch(/Active sources.*active_sources/)
})

it('lets me type a new line and an = sign', async () => {
  const api = mockFetch({ ...API })
  await show()
  const known = field('known_series')
  await known.trigger('focus')
  await known.setValue('Tatort = krimi\nSoko =')
  await flushPromises()
  expect(known.element.value).toBe('Tatort = krimi\nSoko =')
  await known.setValue('Tatort = krimi\nSoko = krimi\n')
  expect(known.element.value).toBe('Tatort = krimi\nSoko = krimi\n')
  await known.trigger('blur')
  await press('Speichern')
  expect(parse(sentYaml(api)).known_series).toEqual({ Tatort: 'krimi', Soko: 'krimi' })
})

it('keeps known_series as a list when it was one', async () => {
  const api = mockFetch({ ...API, [`GET ${CONFIG}`]: answer({ ...DATA, known_series: ['Tatort'] }) })
  await show()
  await field('known_series').setValue('Tatort\nSoko')
  await press('Speichern')
  expect(parse(sentYaml(api)).known_series).toEqual(['Tatort', 'Soko'])
})

it('can edit a rule group that is missing in the file', async () => {
  const api = mockFetch({ ...API })
  await show()
  const panel = wrapper.findAll('.v-expansion-panel').find((p) => p.text().includes('title_genre_rules'))!
  expect(panel.text()).toContain('Fehlt in der Datei')
  await panel.findAll('textarea').filter((a) => a.attributes('aria-hidden') === undefined)[0].setValue('soko')
  await press('Speichern')
  expect(parse(sentYaml(api)).title_genre_rules).toEqual({ krimi: ['soko'] })
})

it('does not save an empty number', async () => {
  const api = mockFetch({ ...API })
  await show()
  await field('Mindestzahl im Pool').setValue('')
  expect(wrapper.text()).toContain('Bitte eine ganze Zahl ab 0 angeben.')
  expect(button('Speichern').attributes('disabled')).toBeDefined()
  await field('Mindestzahl im Pool').setValue('5')
  await press('Speichern')
  expect(parse(sentYaml(api)).pool_min_occurrences).toBe(5)
})

it('cannot save after a failed load', async () => {
  const api = mockFetch({
    ...API, [`GET ${CONFIG}`]: () => new Response(JSON.stringify({ detail: 'Unknown config keys: x' }), { status: 422 }),
  })
  await show()
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: Unknown config keys: x')
  expect(button('Speichern').attributes('disabled')).toBeDefined()
  expect(button('YAML').attributes('disabled')).toBeDefined()
  api.answers[`GET ${CONFIG}`] = answer()
  await press('Erneut laden')
  await openAll()
  expect(field('media_root').element.value).toBe('/media')
})

it('asks before switching between form and YAML with unsaved edits', async () => {
  mockFetch({ ...API })
  await show()
  await field('media_root').setValue('/neu')
  await press('YAML')
  expect(current.value?.title).toBe('Ungespeicherte Änderungen verwerfen?')
  settle(false)
  await flushPromises()
  expect(field('media_root').element.value).toBe('/neu')
  await press('YAML')
  settle(true)
  await flushPromises()
  expect(wrapper.find<HTMLTextAreaElement>('textarea[aria-label="config.yaml"]').element.value).toContain('media_root: /media')
})

it('asks before leaving with unsaved edits', async () => {
  mockFetch({ ...API })
  const router = await show()
  await field('media_root').setValue('/neu')
  const left = router.push('/weg')
  await vi.waitFor(() => expect(current.value).not.toBeNull())
  settle(false)
  await left
  expect(router.currentRoute.value.path).toBe('/test')
})

it('checks and saves YAML and shows the reason of the server', async () => {
  const api = mockFetch({
    ...API,
    [`POST ${CONFIG}/validate`]: () => new Response(JSON.stringify({ detail: 'Zeile 3 falsch' }), { status: 422 }),
  })
  await show()
  await press('YAML')
  await wrapper.find('textarea[aria-label="config.yaml"]').setValue('a: 1')
  await press('Prüfen')
  expect(wrapper.text()).toContain('Die Konfiguration ist ungültig: Zeile 3 falsch')
  api.answers[`POST ${CONFIG}/validate`] = { status: 'valid' }
  await press('Prüfen')
  expect(wrapper.text()).toContain('Die Konfiguration ist gültig.')
  expect(wrapper.text()).not.toContain('Zeile 3')
  await press('Speichern')
  expect(sentYaml(api)).toBe('a: 1')
})

it('keeps what is typed while a save is on its way', async () => {
  let finish!: (value: unknown) => void
  const api = mockFetch({ ...API, [`PUT ${CONFIG}`]: () => new Promise((resolve) => { finish = resolve }) })
  await show()
  await field('media_root').setValue('/neu')
  await press('Speichern')
  await field('log_file').setValue('/spaeter')
  api.answers[`GET ${CONFIG}`] = answer({ ...DATA, media_root: '/neu' })
  finish({ status: 'saved' })
  await flushPromises()
  expect(field('log_file').element.value).toBe('/spaeter')
  expect(button('Speichern').attributes('disabled')).toBeUndefined()
  api.answers[`PUT ${CONFIG}`] = { status: 'saved' }
  await press('Speichern')
  expect(parse((api.sent('PUT')[1].body as { yaml: string }).yaml)).toEqual({ ...DATA, media_root: '/neu', log_file: '/spaeter' })
})

it('discards a number the file does not have', async () => {
  const { pool_min_occurrences: _, ...without } = DATA
  mockFetch({ ...API, [`GET ${CONFIG}`]: answer(without) })
  await show()
  await field('Mindestzahl im Pool').setValue('9')
  await press('Verwerfen')
  expect(field('Mindestzahl im Pool').element.value).toBe('')
})

it('asks before a save that cannot keep the comments', async () => {
  const api = mockFetch({ ...API, [`GET ${CONFIG}`]: { data: DATA, yaml: `# Kommentar\n${stringify(DATA)}`.replace('- tatort', '- &x tatort').replace('- crime', '- *x') } })
  await show()
  await field('media_root').setValue('/neu')
  await press('Speichern')
  expect(current.value?.title).toBe('Ohne Kommentare speichern?')
  settle(false)
  await flushPromises()
  expect(api.sent('PUT')).toEqual([])
  expect(field('media_root').element.value).toBe('/neu')
  await press('Speichern')
  settle(true)
  await flushPromises()
  expect(parse(sentYaml(api))).toEqual({ ...DATA, media_root: '/neu' })
})

it('speaks of an invalid file only when the server says so', async () => {
  mockFetch({ ...API, [`GET ${CONFIG}`]: 502 })
  await show()
  expect(wrapper.text()).toContain('HTTP 502')
  expect(wrapper.text()).not.toContain('Eine ungültige Datei')
})
