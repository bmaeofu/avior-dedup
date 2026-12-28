import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it } from 'vitest'
import { ref } from 'vue'
import { setLocale } from '../i18n'
import { mountApp } from '../test/mount'
import { useConfirm } from './useConfirm'
import { useUnsavedChanges } from './useUnsavedChanges'

let wrapper: VueWrapper
const { current, settle } = useConfirm()
const page = (dirty: boolean) => ({ setup() { useUnsavedChanges(ref(dirty)); return () => null } })
const closing = () => {
  const event = new Event('beforeunload', { cancelable: true })
  window.dispatchEvent(event)
  return event.defaultPrevented
}

beforeEach(() => setLocale('de'))
afterEach(() => wrapper.unmount())

it('stays on the page when leaving is declined', async () => {
  const app = await mountApp(page(true))
  wrapper = app.wrapper
  const leaving = app.router.push('/other')
  await flushPromises()
  expect(current.value!.title).toBe('Ungespeicherte Änderungen verwerfen?')
  settle(false)
  await leaving
  expect(app.router.currentRoute.value.path).toBe('/test')
})

it('leaves when the question is accepted', async () => {
  const app = await mountApp(page(true))
  wrapper = app.wrapper
  const leaving = app.router.push('/other')
  await flushPromises()
  settle(true)
  await leaving
  expect(app.router.currentRoute.value.path).toBe('/other')
})

it('leaves without a question when nothing changed', async () => {
  const app = await mountApp(page(false))
  wrapper = app.wrapper
  await app.router.push('/other')
  expect(current.value).toBeNull()
  expect(app.router.currentRoute.value.path).toBe('/other')
})

it('lets the browser warn only while there are changes', async () => {
  ;({ wrapper } = await mountApp(page(true)))
  expect(closing()).toBe(true)
  wrapper.unmount()
  expect(closing()).toBe(false)
  ;({ wrapper } = await mountApp(page(false)))
  expect(closing()).toBe(false)
})

it('asks once per attempt when two parts of a page have changes', async () => {
  const app = await mountApp({
    setup() {
      useUnsavedChanges(ref(true))
      useUnsavedChanges(ref(true))
      return () => null
    },
  })
  wrapper = app.wrapper
  const declined = app.router.push('/other')
  await flushPromises()
  settle(false)
  await declined
  expect(app.router.currentRoute.value.path).toBe('/test')

  const accepted = app.router.push('/other')
  await flushPromises()
  expect(current.value).not.toBeNull()
  settle(true)
  await flushPromises()
  expect(current.value).toBeNull()
  await accepted
  expect(app.router.currentRoute.value.path).toBe('/other')
})
