import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { defineComponent, h, ref } from 'vue'
import { setLocale } from '../i18n'
import { mountApp } from '../test/mount'
import ListEditor from './ListEditor.vue'

const items = ref<string[]>([])
const pending = ref(false)
const Host = defineComponent({
  render: () => h(ListEditor, {
    modelValue: items.value,
    'onUpdate:modelValue': (value: string[]) => { items.value = value },
    'onUpdate:pending': (value: boolean) => { pending.value = value },
  }),
})

let wrapper: VueWrapper
const input = () => wrapper.find<HTMLInputElement>('input')
async function paste(text: string) {
  const event = Object.assign(new Event('paste', { bubbles: true, cancelable: true }), {
    clipboardData: { getData: () => text },
  })
  input().element.dispatchEvent(event)
  await flushPromises()
  return event
}

beforeEach(async () => {
  setLocale('de')
  items.value = ['a']
  pending.value = false
  ;({ wrapper } = await mountApp(Host))
})
afterEach(() => wrapper.unmount())

it('takes over typed text when the field is left', async () => {
  await input().setValue('b')
  expect(pending.value).toBe(true)
  await input().trigger('blur')
  expect(items.value).toEqual(['a', 'b'])
  expect(pending.value).toBe(false)
})

it('drops typed text on Escape', async () => {
  await input().setValue('b')
  await input().trigger('keydown', { key: 'Escape' })
  expect(input().element.value).toBe('')
  expect(pending.value).toBe(false)
  expect(items.value).toEqual(['a'])
})

it('adds every pasted line once', async () => {
  const event = await paste('b\r\n\n a \nc\nb')
  expect(event.defaultPrevented).toBe(true)
  expect(items.value).toEqual(['a', 'b', 'c'])
})

it('keeps a normal paste in the field', async () => {
  const event = await paste('b')
  expect(event.defaultPrevented).toBe(false)
  expect(items.value).toEqual(['a'])
})

it('reports an entry that is being changed', async () => {
  await wrapper.find('[aria-label="Eintrag a bearbeiten"]').trigger('click')
  await input().setValue('neu')
  expect(pending.value).toBe(true)
  await input().trigger('keydown', { key: 'Enter' })
  expect(items.value).toEqual(['neu'])
  expect(pending.value).toBe(false)
})

it('keeps typed text when only the window loses the focus', async () => {
  const focus = vi.spyOn(document, 'hasFocus').mockReturnValue(false)
  await input().setValue('sibling:.nfo:')
  await input().trigger('blur')
  focus.mockRestore()
  expect(items.value).toEqual(['a'])
  expect(input().element.value).toBe('sibling:.nfo:')
  expect(pending.value).toBe(true)
})

it('takes over typed text when the pointer is released elsewhere', async () => {
  await input().setValue('b')
  document.body.dispatchEvent(new MouseEvent('mousedown', { bubbles: true }))
  await input().trigger('blur')
  expect(items.value).toEqual(['a'])
  // dragged away: no click follows
  document.body.dispatchEvent(new MouseEvent('mouseup', { bubbles: true }))
  await vi.waitFor(() => expect(items.value).toEqual(['a', 'b']))
})
