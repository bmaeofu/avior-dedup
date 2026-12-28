import { expect, it } from 'vitest'

// Views and components that are fully translated; grows with every module.
const TRANSLATED = [
  '../components/ConfirmDialog.vue',
  '../components/RunDetail.vue',
  '../components/RunList.vue',
  '../components/RunLog.vue',
  '../components/RunStatus.vue',
  '../components/SaveBar.vue',
  '../views/ScraperRunDetailView.vue',
  '../views/ScraperRunsView.vue',
]

const sources = import.meta.glob<string>('../{components,views}/*.vue', {
  query: '?raw', import: 'default', eager: true,
})
// unbound attributes only: `:label="…"` is code
const FIXED_TEXT = /\s(?:label|hint|placeholder|title|aria-label)="[^"]*\p{L}{2}[^"]*"/gu

it.each(TRANSLATED)('%s has no fixed text in its attributes', (file) => {
  expect(sources[file], 'file exists').toBeTypeOf('string')
  expect(sources[file].match(FIXED_TEXT) ?? []).toEqual([])
})
