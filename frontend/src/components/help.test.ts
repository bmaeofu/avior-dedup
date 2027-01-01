import { flushPromises } from '@vue/test-utils'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { mockFetch } from '../test/fetch'
import { mountApp } from '../test/mount'
import AddRatingView from '../views/AddRatingView.vue'
import { setLocale } from '../i18n'

const ANSWERS = {
  'GET /api/selection/settings/add_rating': {
    switches: { '--use-plot-similarity': true },
    numbers: { '--low-score-threshold': '12' },
  },
  'GET /api/addrating/info': { movie_nfo_lib: '1.2.21', llm: { models: [], error: null } },
  'GET /api/addrating/source-dirs': { dirs: [] },
}

beforeEach(() => setLocale('de'))
afterEach(() => {
  vi.unstubAllGlobals()
  setLocale('de')
})

it('opens option help from an info button and closes it again', async () => {
  mockFetch(ANSWERS)
  const { wrapper } = await mountApp(AddRatingView)
  const button = wrapper.find<HTMLButtonElement>(
    'button[aria-label="Hilfe zu Schwellwert für niedrige Bewertung"]',
  )
  expect(button.exists()).toBe(true)
  await button.trigger('click')
  await flushPromises()
  expect(document.body.textContent).toContain('Hilfe zu Schwellwert für niedrige Bewertung')
  expect(document.body.textContent).toContain('NFOs unter diesem Gesamtscore gelten als niedrig bewertet')
  const close = document.querySelector<HTMLButtonElement>('button[aria-label="Hilfe schließen"]')
  expect(close).not.toBeNull()
  close!.click()
  await flushPromises()
  expect(document.body.textContent).not.toContain('NFOs unter diesem Gesamtscore gelten als niedrig bewertet')
  expect(wrapper.findAll('button.help-button').length).toBeGreaterThan(20)
  wrapper.unmount()
})
