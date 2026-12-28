import { afterEach, beforeEach, expect, it } from 'vitest'
import type { VueWrapper } from '@vue/test-utils'
import { setLocale } from '../i18n'
import { mountApp } from '../test/mount'
import ActionTable from './ActionTable.vue'

let wrapper: VueWrapper
beforeEach(() => setLocale('de'))
afterEach(() => wrapper.unmount())

it('marks files that could not be moved as an error', async () => {
  ;({ wrapper } = await mountApp(ActionTable, { props: { counts: { ERROR_MOVE: 7 } } }))
  expect(wrapper.text()).toContain('Verschieben fehlgeschlagen')
  const icon = wrapper.find('tbody .v-icon')
  expect(icon.classes()).toContain('mdi-alert-circle')
  expect(icon.classes()).toContain('text-error')
})

// every action of dedup/planner.py and searchmove/runner.py
it.each([
  'KEEP', 'KEEP_MC', 'KEEP_WITH_ERRORS', 'KEEP_MC_WITH_ERRORS',
  'KEEP_WITH_LONGER_DURATION', 'KEEP_MC_WITH_LONGER_DURATION',
  'KEEP_WITH_SHORTER_DURATION', 'KEEP_MC_WITH_SHORTER_DURATION',
  'DUPLICATE', 'DUPLICATE_WITH_ERRORS', 'DUPLICATE_WITH_ERRORS_MC',
  'DUPLICATE_WITH_LONGER_DURATION', 'DUPLICATE_WITH_SHORTER_DURATION',
  'NO_VIDEO', 'SKIP_EXISTS', 'ERROR_MOVE',
  'test run', 'already exists', 'copied', 'moved', 'deleted', 'error: x',
])('knows the action %s', async (action) => {
  ;({ wrapper } = await mountApp(ActionTable, { props: { counts: { [action]: 1 } } }))
  expect(wrapper.find('tbody .v-icon').classes()).not.toContain('mdi-help-circle')
})
