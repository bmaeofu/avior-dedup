import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import SavedPathField from './SavedPathField.vue'

const DIRS = 'GET /api/scraper/source-dirs'
const dirs = (...paths: string[]) => ({ dirs: paths.map((path, i) => ({ id: i + 1, path })) })

const path = ref('')
const Host = defineComponent({
  render: () => h(SavedPathField, {
    module: 'scraper',
    label: 'Quellverzeichnis',
    modelValue: path.value,
    'onUpdate:modelValue': (value: string) => { path.value = value },
  }),
})

let wrapper: VueWrapper
const button = (text: string) => wrapper.findAll('button').find((b) => b.text() === text)!
const disabled = (text: string) => button(text).attributes('disabled') !== undefined
const pageButton = (text: string) =>
  [...document.body.querySelectorAll('button')].find((b) => b.textContent?.trim() === text)!
async function click(text: string) {
  await button(text).trigger('click')
  await flushPromises()
}

beforeEach(() => {
  setLocale('de')
  path.value = ''
})
afterEach(() => {
  wrapper.unmount()
  vi.unstubAllGlobals()
})

it('offers saved paths and starts with the first', async () => {
  mockFetch({ [DIRS]: dirs('/media/a', '/media/b') })
  ;({ wrapper } = await mountApp(Host))
  expect(path.value).toBe('/media/a')
  expect(wrapper.find('input').element.value).toBe('/media/a')
  expect(disabled('Pfad merken')).toBe(true)
  expect(disabled('Aus Vorschlägen entfernen')).toBe(false)
})

it('keeps a path that was typed before the suggestions arrived', async () => {
  let answer!: (body: unknown) => void
  mockFetch({ [DIRS]: () => new Promise((resolve) => { answer = resolve }) })
  ;({ wrapper } = await mountApp(Host))
  await wrapper.find('input').setValue('/media/x')
  answer(dirs('/media/a'))
  await flushPromises()
  expect(path.value).toBe('/media/x')
})

it('remembers a new path', async () => {
  const api = mockFetch({
    [DIRS]: dirs(),
    'POST /api/scraper/source-dirs': { dir: { id: 1, path: '/media/x' } },
  })
  ;({ wrapper } = await mountApp(Host))
  expect(disabled('Pfad merken')).toBe(true)
  await wrapper.find('input').setValue(' /media/x ')
  api.answers[DIRS] = dirs('/media/x')
  await click('Pfad merken')
  expect(api.sent('POST').map((call) => call.body)).toEqual([{ path: '/media/x' }])
  expect(disabled('Pfad merken')).toBe(true)
})

it('is content when the path was saved elsewhere', async () => {
  const api = mockFetch({ [DIRS]: dirs(), 'POST /api/scraper/source-dirs': 409 })
  ;({ wrapper } = await mountApp(Host))
  await wrapper.find('input').setValue('/media/x')
  api.answers[DIRS] = dirs('/media/x')
  await click('Pfad merken')
  expect(wrapper.text()).toContain('Der Pfad ist bereits gemerkt.')
  expect(wrapper.text()).not.toContain('konnte nicht')
  expect(disabled('Pfad merken')).toBe(true)
})

it('names why a path could not be remembered', async () => {
  mockFetch({ [DIRS]: dirs(), 'POST /api/scraper/source-dirs': 500 })
  ;({ wrapper } = await mountApp(Host))
  await wrapper.find('input').setValue('/media/x')
  await click('Pfad merken')
  expect(wrapper.text()).toContain('Der Pfad konnte nicht gemerkt werden: HTTP 500')
})

it('removes exactly the shown path although positions have moved', async () => {
  const api = mockFetch({
    [DIRS]: dirs('/media/a', '/media/b'),
    'DELETE /api/scraper/source-dirs/1': 204,
    'DELETE /api/scraper/source-dirs/2': 204,
  })
  ;({ wrapper } = await mountApp(Host))
  await wrapper.find('input').setValue('/media/b')
  // another tab removed /media/a in the meantime
  api.answers[DIRS] = dirs('/media/b')
  await click('Aus Vorschlägen entfernen')
  expect(api.sent('DELETE').map((call) => call.url)).toEqual(['/api/scraper/source-dirs/1'])
  // the source of the next run does not change by itself
  expect(path.value).toBe('/media/b')
})

it('sends nothing when the shown path is already gone', async () => {
  const api = mockFetch({ [DIRS]: dirs('/media/a', '/media/b') })
  ;({ wrapper } = await mountApp(Host))
  api.answers[DIRS] = dirs('/media/b')
  await click('Aus Vorschlägen entfernen')
  expect(api.sent('DELETE')).toEqual([])
  expect(disabled('Aus Vorschlägen entfernen')).toBe(true)
})

it('keeps the field usable when suggestions cannot be loaded', async () => {
  mockFetch({ [DIRS]: 500 })
  ;({ wrapper } = await mountApp(Host))
  await wrapper.find('input').setValue('/media/x')
  expect(path.value).toBe('/media/x')
})

it('takes over a folder from the picker', async () => {
  mockFetch({
    [DIRS]: dirs('/media/a'),
    'GET /api/fs/dirs?path=%2Fmedia%2Fa':
      { path: '/media/a', parent: '/media', dirs: [{ name: 'sub', path: '/media/a/sub' }] },
    'GET /api/fs/dirs?path=%2Fmedia%2Fa%2Fsub': { path: '/media/a/sub', parent: '/media/a', dirs: [] },
  })
  ;({ wrapper } = await mountApp(Host))
  await wrapper.find('button[aria-label="Ordner auswählen"]').trigger('click')
  await flushPromises()
  const folder = [...document.body.querySelectorAll<HTMLElement>('.v-list-item')]
    .find((item) => item.textContent?.trim() === 'sub')!
  folder.click()
  await flushPromises()
  expect(document.body.textContent).toContain('Keine Unterordner')
  pageButton('Auswählen').click()
  await flushPromises()
  expect(path.value).toBe('/media/a/sub')
})
