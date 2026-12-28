import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import { pressFrom } from '../test/pointer'
import ConfigEditor from './ConfigEditor.vue'
import TemplateEditor from './TemplateEditor.vue'

const GET = 'GET /api/config/searchmove_templates'
const PUT = 'PUT /api/config/searchmove_templates'
const TEMPLATES = [{ name: 'Alt', extensions: ['.nfo'], search_expressions: ['a:exists'] }]

let wrapper: VueWrapper
const button = (text: string) => wrapper.findAll('button').find((b) => b.text() === text)!
const disabled = (text: string) => button(text).attributes('disabled') !== undefined

beforeEach(() => setLocale('de'))
afterEach(() => {
  wrapper.unmount()
  vi.unstubAllGlobals()
})

it('cannot overwrite the templates after a failed load', async () => {
  const api = mockFetch({ [GET]: 500, [PUT]: 204 })
  ;({ wrapper } = await mountApp(TemplateEditor))
  expect(disabled('Speichern')).toBe(true)
  // an entry that could never be saved must not be started either
  expect(disabled('Add Template')).toBe(true)
  await button('Speichern').trigger('click')
  expect(api.sent('PUT')).toEqual([])
})

it('keeps template edits made while a save is on its way', async () => {
  let finish!: (status: number) => void
  const api = mockFetch({ [GET]: TEMPLATES, [PUT]: () => new Promise((resolve) => { finish = resolve }) })
  ;({ wrapper } = await mountApp(TemplateEditor))
  await button('Add Template').trigger('click')
  await button('Speichern').trigger('click')
  await button('Add Template').trigger('click')
  finish(204)
  await flushPromises()
  expect((api.sent('PUT')[0].body as { content: unknown[] }).content).toHaveLength(2)
  expect(wrapper.text().match(/New template/g)).toHaveLength(2)
  expect(disabled('Speichern')).toBe(false)
  expect(wrapper.text()).not.toContain('Gespeichert')
})

it('keeps list entries added while a save is on its way', async () => {
  let finish!: (status: number) => void
  mockFetch({
    'GET /api/config/ignored_dirs': ['a'],
    'PUT /api/config/ignored_dirs': () => new Promise((resolve) => { finish = resolve }),
  })
  ;({ wrapper } = await mountApp(ConfigEditor, { props: { configName: 'ignored_dirs' } }))
  const add = async (text: string) => {
    await wrapper.find('input').setValue(text)
    await wrapper.find('input').trigger('keydown', { key: 'Enter' })
  }
  await add('erster')
  await button('Speichern').trigger('click')
  await add('zweiter')
  finish(204)
  await flushPromises()
  expect(wrapper.text()).toContain('zweiter')
  expect(disabled('Speichern')).toBe(false)
})

it('treats an empty template file as an empty, unchanged list', async () => {
  mockFetch({ [GET]: () => null })
  ;({ wrapper } = await mountApp(TemplateEditor))
  expect(disabled('Verwerfen')).toBe(true)
  await button('Add Template').trigger('click')
  await button('Verwerfen').trigger('click')
  expect(wrapper.text()).not.toContain('New template')
})

it('saves edits once and is clean afterwards', async () => {
  const api = mockFetch({ [GET]: TEMPLATES, [PUT]: 204 })
  ;({ wrapper } = await mountApp(TemplateEditor))
  expect(disabled('Speichern')).toBe(true)
  await button('Add Template').trigger('click')
  expect(disabled('Speichern')).toBe(false)
  await button('Speichern').trigger('click')
  await flushPromises()
  expect(api.sent('PUT').map((call) => call.body)).toEqual([{
    content: [...TEMPLATES, { name: 'New template', extensions: ['.nfo'], search_expressions: [''] }],
  }])
  expect(disabled('Speichern')).toBe(true)
  expect(wrapper.text()).toContain('Gespeichert')
})

it('keeps edits after a failed save', async () => {
  mockFetch({ [GET]: TEMPLATES, [PUT]: 500 })
  ;({ wrapper } = await mountApp(TemplateEditor))
  await button('Add Template').trigger('click')
  await button('Speichern').trigger('click')
  await flushPromises()
  expect(wrapper.text()).toContain('New template')
  expect(disabled('Speichern')).toBe(false)
})

it('discard restores the loaded templates', async () => {
  mockFetch({ [GET]: TEMPLATES })
  ;({ wrapper } = await mountApp(TemplateEditor))
  await button('Add Template').trigger('click')
  await button('Verwerfen').trigger('click')
  expect(wrapper.text()).toContain('Alt')
  expect(wrapper.text()).not.toContain('New template')
  expect(disabled('Verwerfen')).toBe(true)
})

it('config lists cannot be saved after a failed load either', async () => {
  const api = mockFetch({ 'GET /api/config/ignored_dirs': 500, 'PUT /api/config/ignored_dirs': 204 })
  ;({ wrapper } = await mountApp(ConfigEditor, { props: { configName: 'ignored_dirs' } }))
  expect(disabled('Speichern')).toBe(true)
  await button('Speichern').trigger('click')
  expect(api.sent('PUT')).toEqual([])
})

it('config lists save an added entry', async () => {
  const api = mockFetch({ 'GET /api/config/ignored_dirs': ['a'], 'PUT /api/config/ignored_dirs': 204 })
  ;({ wrapper } = await mountApp(ConfigEditor, { props: { configName: 'ignored_dirs' } }))
  const input = wrapper.find('input')
  await input.setValue('b')
  await input.trigger('keydown', { key: 'Enter' })
  await button('Speichern').trigger('click')
  await flushPromises()
  expect(api.sent('PUT')[0].body).toEqual({ content: ['a', 'b'] })
  expect(disabled('Speichern')).toBe(true)
})

it('saves a list entry that is still being typed', async () => {
  const api = mockFetch({ 'GET /api/config/ignored_dirs': ['a'], 'PUT /api/config/ignored_dirs': 204 })
  ;({ wrapper } = await mountApp(ConfigEditor, { props: { configName: 'ignored_dirs' } }))
  await wrapper.find('input').setValue('b')
  expect(disabled('Speichern')).toBe(false)
  // a click on the button leaves the field first
  await wrapper.find('input').trigger('blur')
  await button('Speichern').trigger('click')
  await flushPromises()
  expect(api.sent('PUT')[0].body).toEqual({ content: ['a', 'b'] })
})

it.each([
  ['templates', TemplateEditor, GET, TEMPLATES, {}],
  ['a config list', ConfigEditor, 'GET /api/config/ignored_dirs', ['a'], { configName: 'ignored_dirs' }],
])('loads %s again after a failure', async (_name, editor, request, content, props) => {
  const api = mockFetch({ [request]: 500 })
  ;({ wrapper } = await mountApp(editor, { props }))
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: HTTP 500')
  api.answers[request] = content
  await button('Erneut laden').trigger('click')
  await flushPromises()
  expect(wrapper.text()).not.toContain('Laden fehlgeschlagen')
  // the content just loaded is not a change
  expect(disabled('Speichern')).toBe(true)
  expect(disabled('Verwerfen')).toBe(true)
})

it('removes a template although one of its fields is still being typed in', async () => {
  mockFetch({ [GET]: TEMPLATES })
  ;({ wrapper } = await mountApp(TemplateEditor))
  await button('Add Template').trigger('click')
  await flushPromises()
  const field = wrapper.find('input[aria-label^="Neuer Eintrag"]')
  await field.setValue('half')
  await pressFrom(field, button('Remove'))
  expect(wrapper.text()).not.toContain('New template')
  expect(disabled('Speichern')).toBe(true)
})
