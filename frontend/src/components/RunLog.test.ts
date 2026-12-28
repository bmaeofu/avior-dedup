import type { VueWrapper } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { nextTick, reactive } from 'vue'
import { setLocale } from '../i18n'
import { mountApp } from '../test/mount'
import RunLog from './RunLog.vue'
import RunStatus from './RunStatus.vue'

let wrapper: VueWrapper
beforeEach(() => setLocale('de'))
afterEach(() => wrapper.unmount())

describe('RunStatus', () => {
  it.each([
    ['running', 'Läuft', 'Running'],
    ['completed', 'Abgeschlossen', 'Completed'],
    ['failed', 'Fehlgeschlagen', 'Failed'],
    ['cancelled', 'Abgebrochen', 'Cancelled'],
    ['paused', 'paused', 'paused'],
  ])('%s is named in both languages', async (status, german, english) => {
    ;({ wrapper } = await mountApp(RunStatus, { props: { status } }))
    expect(wrapper.text()).toBe(german)
    setLocale('en')
    await nextTick()
    expect(wrapper.text()).toBe(english)
  })
})

describe('RunLog', () => {
  async function log(scrollTop: number) {
    const lines = reactive(['a', 'b'])
    ;({ wrapper } = await mountApp(RunLog, { props: { lines, running: true } }))
    const element = wrapper.find('pre').element
    let height = 500
    Object.defineProperty(element, 'clientHeight', { value: 100 })
    Object.defineProperty(element, 'scrollHeight', { get: () => height })
    element.scrollTop = scrollTop
    await wrapper.find('pre').trigger('scroll')
    return { element, append: async () => { height += 20; lines.push('c'); await nextTick() } }
  }
  const jump = () => wrapper.findAll('button').find((b) => b.text() === 'Zum Ende')

  it('follows new lines while at the end', async () => {
    const { element, append } = await log(400)
    await append()
    expect(element.scrollTop).toBe(520)
    expect(jump()).toBeUndefined()
  })

  it('stays put when the user scrolled up, and offers to jump back', async () => {
    const { element, append } = await log(0)
    await append()
    expect(element.scrollTop).toBe(0)
    await jump()!.trigger('click')
    expect(element.scrollTop).toBe(520)
    await append()
    expect(element.scrollTop).toBe(540)
  })

  it.each([[true, 'Noch keine Ausgabe.'], [false, 'Keine Ausgabe.']])(
    'says whether output is still expected (running: %s)', async (running, text) => {
      ;({ wrapper } = await mountApp(RunLog, { props: { lines: [], running } }))
      expect(wrapper.find('pre').text()).toBe(text)
    })
})
