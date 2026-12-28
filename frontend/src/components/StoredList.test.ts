import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import { pressFrom } from '../test/pointer'
import ScraperGenresView from '../views/ScraperGenresView.vue'
import ScraperIgnoredDirsView from '../views/ScraperIgnoredDirsView.vue'

const GENRES = '/api/scraper/genres'
const DIRS = '/api/scraper/ignored-dirs'

let wrapper: VueWrapper
const button = (text: string) => wrapper.findAll('button').find((b) => b.text() === text)!
const disabled = (text: string) => button(text).attributes('disabled') !== undefined
async function add(text: string) {
  await wrapper.find('input').setValue(text)
  await wrapper.find('input').trigger('keydown', { key: 'Enter' })
}

beforeEach(() => setLocale('de'))
afterEach(() => {
  wrapper.unmount()
  vi.unstubAllGlobals()
})

it('loads, edits and saves the list', async () => {
  const api = mockFetch({ [`GET ${GENRES}`]: { genres: ['a'] }, [`PUT ${GENRES}`]: 204 })
  ;({ wrapper } = await mountApp(ScraperGenresView))
  expect(wrapper.text()).toContain('1 Eintrag')
  expect(disabled('Speichern')).toBe(true)
  await add('b')
  await button('Speichern').trigger('click')
  await flushPromises()
  expect(api.sent('PUT').map((call) => call.body)).toEqual([{ genres: ['a', 'b'] }])
  expect(wrapper.text()).toContain('Gespeichert')
  expect(disabled('Speichern')).toBe(true)
})

it('cannot save after a failed load and offers a retry', async () => {
  const api = mockFetch({ [`GET ${GENRES}`]: 500 })
  ;({ wrapper } = await mountApp(ScraperGenresView))
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: HTTP 500')
  expect(wrapper.find('input').exists()).toBe(false)
  expect(disabled('Speichern')).toBe(true)

  api.answers[`GET ${GENRES}`] = { genres: ['a'] }
  await button('Erneut laden').trigger('click')
  await flushPromises()
  expect(wrapper.text()).not.toContain('Laden fehlgeschlagen')
  expect(wrapper.text()).toContain('1 Eintrag')
  expect(wrapper.find('input').exists()).toBe(true)
})

it('names the reason and keeps the edits when saving fails', async () => {
  mockFetch({ [`GET ${GENRES}`]: { genres: ['a'] }, [`PUT ${GENRES}`]: 500 })
  ;({ wrapper } = await mountApp(ScraperGenresView))
  await add('b')
  await button('Speichern').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('Speichern fehlgeschlagen: HTTP 500')
  expect(wrapper.text()).toContain('2 Einträge')
  expect(disabled('Speichern')).toBe(false)
  expect(wrapper.text()).not.toContain('Erneut laden')
})

it('explains why an empty genre list cannot be saved', async () => {
  mockFetch({ [`GET ${GENRES}`]: { genres: ['a'] } })
  ;({ wrapper } = await mountApp(ScraperGenresView))
  await wrapper.find('[aria-label="Eintrag a entfernen"]').trigger('click')
  expect(wrapper.text()).toContain('Mindestens ein Genre ist nötig.')
  expect(disabled('Speichern')).toBe(true)
  // text being typed becomes an entry as soon as the button is clicked
  await wrapper.find('input').setValue('b')
  expect(disabled('Speichern')).toBe(false)
})

it('may save an empty list of ignored directories', async () => {
  const api = mockFetch({ [`GET ${DIRS}`]: { dirs: ['x'] }, [`PUT ${DIRS}`]: 204 })
  ;({ wrapper } = await mountApp(ScraperIgnoredDirsView))
  await wrapper.find('[aria-label="Eintrag x entfernen"]').trigger('click')
  await button('Speichern').trigger('click')
  await flushPromises()
  expect(api.sent('PUT')[0].body).toEqual({ dirs: [] })
})

it('saves text that is still being typed with one click', async () => {
  const api = mockFetch({ [`GET ${GENRES}`]: { genres: ['a'] }, [`PUT ${GENRES}`]: 204 })
  ;({ wrapper } = await mountApp(ScraperGenresView))
  await wrapper.find('input').setValue('b')
  await pressFrom(wrapper.find('input'), button('Speichern'), () => {
    expect(wrapper.text()).toContain('1 Eintrag')
  })
  expect(api.sent('PUT').map((call) => call.body)).toEqual([{ genres: ['a', 'b'] }])
})

it('discards text that is still being typed', async () => {
  mockFetch({ [`GET ${GENRES}`]: { genres: ['a'] } })
  ;({ wrapper } = await mountApp(ScraperGenresView))
  await wrapper.find('input').setValue('b')
  await pressFrom(wrapper.find('input'), button('Verwerfen'))
  expect(wrapper.text()).toContain('1 Eintrag')
  expect(wrapper.find('input').element.value).toBe('')
  expect(disabled('Speichern')).toBe(true)
})

it.each([
  ['no JSON', () => new Response('<html>login</html>', { status: 200 })],
  ['another structure', () => new Response('{}', { status: 200 })],
])('does not take an answer with %s for an empty list', async (_name, answer) => {
  vi.stubGlobal('fetch', async () => answer())
  ;({ wrapper } = await mountApp(ScraperIgnoredDirsView))
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: Unerwartete Antwort des Servers')
  expect(wrapper.find('input').exists()).toBe(false)
  expect(disabled('Speichern')).toBe(true)
})
