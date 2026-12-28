import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useConfirm } from '../composables/useConfirm'
import { setLocale } from '../i18n'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import MoveTranscodedPlanView from './MoveTranscodedPlanView.vue'

const FILE = '/api/movetranscoded/plan-files/'
const file = (name: string, content: string) => ({ [`GET ${FILE}${name}`]: { name, content } })
const SAVED = { status: 'saved', path: '', lines: 1 }
const FILES = {
  ...file('moveplan', '/a|/tv\n/b|/tv\n/c|/tv\n'),
  ...file('to_be_moved', '/a|/tv\n'),
  ...file('moveplan_krimi', '/a|/tv\n/b|/tv\n'),
  ...file('moveplan_org_dok', '/c|/tv\n'),
  [`PUT ${FILE}moveplan`]: SAVED,
  [`PUT ${FILE}to_be_moved`]: SAVED,
}

const { current, settle } = useConfirm()
let wrapper: VueWrapper
const area = (name: string) => wrapper.find<HTMLTextAreaElement>(`textarea[aria-label="${name}.txt"]`)
const button = (label: string, index = 0) => wrapper.findAll('button').filter((b) => b.text() === label)[index]
async function press(label: string, index = 0) {
  await button(label, index).trigger('click')
  await flushPromises()
}
async function choose(...categories: string[]) {
  wrapper.findAllComponents({ name: 'VSelect' })[0].vm.$emit('update:modelValue', categories)
  await flushPromises()
}
const show = async () => {
  const app = await mountApp(MoveTranscodedPlanView)
  wrapper = app.wrapper
  return app.router
}

beforeEach(() => setLocale('de'))
afterEach(() => {
  if (current.value) settle(false)
  wrapper.unmount()
  vi.unstubAllGlobals()
})

it('shows what apply will move before the result of the scan', async () => {
  mockFetch({ ...FILES })
  await show()
  expect(wrapper.findAll('textarea[aria-label]').map((a) => a.attributes('aria-label')))
    .toEqual(['to_be_moved.txt', 'moveplan.txt'])
  expect(wrapper.text()).toContain('1 Aufnahme wird verschoben')
  expect(wrapper.text()).toContain('Quelle|Zielverzeichnis')
})

it('saves one file without touching unsaved edits in the other', async () => {
  const api = mockFetch({ ...FILES })
  await show()
  await area('moveplan').setValue('/neu|/tv')
  await area('to_be_moved').setValue('/b|/tv')
  await press('Speichern', 0)
  expect(api.sent('PUT')).toEqual([
    { method: 'PUT', url: `${FILE}to_be_moved`, body: { content: '/b|/tv' } }])
  expect(area('moveplan').element.value).toBe('/neu|/tv')
  await press('Speichern', 1)
  expect(api.sent('PUT')[1]).toMatchObject({ url: `${FILE}moveplan`, body: { content: '/neu|/tv' } })
})

it('cannot save a file that could not be read', async () => {
  const api = mockFetch({ ...FILES, [`GET ${FILE}to_be_moved`]: 500 })
  await show()
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: HTTP 500')
  expect(area('to_be_moved').attributes('disabled')).toBeDefined()
  expect(button('Speichern', 0).attributes('disabled')).toBeDefined()
  await choose('moveplan_krimi')
  expect(button('Hinzufügen').attributes('disabled')).toBeDefined()
  expect(api.sent('PUT')).toEqual([])
  api.answers[`GET ${FILE}to_be_moved`] = { name: 'to_be_moved', content: '/x|/tv' }
  await press('Erneut laden')
  expect(area('to_be_moved').element.value).toBe('/x|/tv')
})

it('adds categories without duplicating lines and says how many were new', async () => {
  const api = mockFetch({ ...FILES })
  await show()
  await choose('moveplan_krimi', 'moveplan_org_dok')
  await press('Hinzufügen')
  expect(area('to_be_moved').element.value).toBe('/a|/tv\n/b|/tv\n/c|/tv\n')
  expect(wrapper.text()).toContain('2 neue Zeilen, 1 schon enthalten')
  expect(wrapper.text()).toContain('Noch nicht gespeichert')
  expect(api.sent('PUT')).toEqual([])
})

it('replaces to_be_moved with the chosen categories after a question', async () => {
  mockFetch({ ...FILES })
  await show()
  await choose('moveplan_org_dok')
  await press('Nur diese verwenden')
  expect(current.value?.title).toBe('Inhalt von to_be_moved.txt ersetzen?')
  settle(false)
  await flushPromises()
  expect(area('to_be_moved').element.value).toBe('/a|/tv\n')
  await press('Nur diese verwenden')
  settle(true)
  await flushPromises()
  expect(area('to_be_moved').element.value).toBe('/c|/tv\n')
})

it('replaces to_be_moved with the whole plan after a question', async () => {
  mockFetch({ ...FILES })
  await show()
  await press('Ganzen Plan verwenden')
  settle(true)
  await flushPromises()
  expect(area('to_be_moved').element.value).toBe('/a|/tv\n/b|/tv\n/c|/tv\n')
})

it('changes nothing when a category cannot be read', async () => {
  mockFetch({ ...FILES, [`GET ${FILE}moveplan_krimi`]: 500 })
  await show()
  await choose('moveplan_org_dok', 'moveplan_krimi')
  await press('Hinzufügen')
  expect(area('to_be_moved').element.value).toBe('/a|/tv\n')
  expect(wrapper.text()).toContain('Laden fehlgeschlagen: HTTP 500')
})

it('offers every category of the server', async () => {
  mockFetch({ ...FILES })
  await show()
  const items = wrapper.findAllComponents({ name: 'VSelect' })[0].props('items') as { value: string }[]
  expect(items.map((item) => item.value).sort()).toEqual([
    'moveplan_dok', 'moveplan_krimi', 'moveplan_musikvideos', 'moveplan_org_dok', 'moveplan_org_krimi',
    'moveplan_org_serie', 'moveplan_org_unterhaltung', 'moveplan_serie', 'moveplan_unterhaltung'])
})

it('adds the marked lines and says when nothing is marked', async () => {
  mockFetch({ ...FILES })
  await show()
  await press('Markierte Zeilen hinzufügen')
  expect(wrapper.text()).toContain('Bitte zuerst Zeilen in moveplan.txt markieren.')
  area('moveplan').element.setSelectionRange(9, 11)
  await press('Markierte Zeilen hinzufügen')
  expect(area('to_be_moved').element.value).toBe('/a|/tv\n/b|/tv\n')
})

it('asks before leaving with unsaved edits', async () => {
  mockFetch({ ...FILES })
  const router = await show()
  await area('moveplan').setValue('x')
  const left = router.push('/weg')
  await vi.waitFor(() => expect(current.value?.title).toBe('Ungespeicherte Änderungen verwerfen?'))
  settle(false)
  await left
  expect(router.currentRoute.value.path).toBe('/test')
})

it('keeps the text and names the reason when saving fails', async () => {
  mockFetch({ ...FILES, [`PUT ${FILE}to_be_moved`]: 500 })
  await show()
  await area('to_be_moved').setValue('/b|/tv')
  await press('Speichern', 0)
  expect(area('to_be_moved').element.value).toBe('/b|/tv')
  expect(wrapper.text()).toContain('Speichern fehlgeschlagen: HTTP 500')
})

it('says that there is no plan yet', async () => {
  mockFetch({ ...file('moveplan', ''), ...file('to_be_moved', '') })
  await show()
  expect(wrapper.text()).toContain('Es gibt noch keinen Plan.')
  expect(wrapper.find('a[href="/movetranscoded"]').exists()).toBe(true)
})

it.each(['Hinzufügen', 'Nur diese verwenden'])('%s changes nothing when the categories are empty', async (action) => {
  mockFetch({ ...FILES, ...file('moveplan_dok', '# move_transcoded move plan — one set per line: <source-video>|<destination-dir>\n') })
  await show()
  await choose('moveplan_dok')
  await press(action)
  expect(current.value).toBeNull()
  expect(area('to_be_moved').element.value).toBe('/a|/tv\n')
  expect(wrapper.text()).toContain('Die Auswahl enthält keine Aufnahmen.')
})

it('keeps what is typed while the file is loaded again', async () => {
  const api = mockFetch({ ...FILES })
  await show()
  let finish!: (value: unknown) => void
  api.answers[`GET ${FILE}to_be_moved`] = () => new Promise((resolve) => { finish = resolve })
  await press('Neu laden')
  await area('to_be_moved').setValue('#/a|/tv')
  finish({ name: 'to_be_moved', content: '/a|/tv\n' })
  await flushPromises()
  expect(area('to_be_moved').element.value).toBe('#/a|/tv')
})
