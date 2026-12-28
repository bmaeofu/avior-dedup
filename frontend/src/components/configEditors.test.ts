import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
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
  await button('Add Template').trigger('click')
  expect(disabled('Speichern')).toBe(true)
  await button('Speichern').trigger('click')
  expect(api.sent('PUT')).toEqual([])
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
