import { flushPromises, type VueWrapper } from '@vue/test-utils'
import { afterEach, expect, it } from 'vitest'
import { h } from 'vue'
import { useConfirm } from '../composables/useConfirm'
import { mountApp } from '../test/mount'

const { confirm, settle } = useConfirm()
let wrapper: VueWrapper
afterEach(() => wrapper.unmount())

it('gives the focus back to the button that asked', async () => {
  const page = { render: () => h('button', { id: 'ask' }, 'Los') }
  ;({ wrapper } = await mountApp(page))
  const button = wrapper.find('#ask').element as HTMLElement
  button.focus()
  void confirm({ title: 'Sicher?', confirmLabel: 'Ja' })
  await flushPromises()
  ;(document.activeElement as HTMLElement).blur()
  settle(false)
  await flushPromises()
  expect(document.activeElement).toBe(button)
})
