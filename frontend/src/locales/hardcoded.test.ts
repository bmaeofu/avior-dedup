import { expect, it } from 'vitest'

// Views and components that are fully translated; grows with every module.
const TRANSLATED = [
  '../components/CliRunForm.vue',
  '../components/ConfirmDialog.vue',
  '../components/DirectoryPicker.vue',
  '../components/ListEditor.vue',
  '../components/LoadState.vue',
  '../components/PageCard.vue',
  '../components/PathField.vue',
  '../components/RunDetail.vue',
  '../components/RunList.vue',
  '../components/RunLog.vue',
  '../components/RunStatus.vue',
  '../components/SaveBar.vue',
  '../components/SavedPathField.vue',
  '../components/StoredList.vue',
  '../views/AddRatingRunDetailView.vue',
  '../views/AddRatingRunsView.vue',
  '../views/AddRatingView.vue',
  '../views/ScraperGenresView.vue',
  '../views/ScraperIgnoredDirsView.vue',
  '../views/ScraperResultsView.vue',
  '../views/ScraperRunDetailView.vue',
  '../views/ScraperRunsView.vue',
  '../views/ScraperView.vue',
]

// names that are the same in every language, and icons
const NAMES = /movie_nfo_lib|\/media|\bmdi-[\w-]+/g

const sources = import.meta.glob<string>('../{components,views}/*.vue', {
  query: '?raw', import: 'default', eager: true,
})
// unbound attributes only: `:label="…"` is code
const FIXED_TEXT = /\s(?:label|hint|placeholder|title|aria-label)="[^"]*\p{L}{2}[^"]*"/gu

/** Text between tags that does not come from an expression. */
function fixedContent(source: string): string[] {
  const template = source.slice(source.indexOf('<template>'), source.lastIndexOf('</template>'))
  return template
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\{\{[\s\S]*?\}\}/g, '')
    // tags, with `>` allowed inside quoted attribute values
    .replace(/<\/?[\w-]+(?:"[^"]*"|[^">])*>/g, '\n')
    .replace(NAMES, '')
    .split('\n').map((text) => text.trim()).filter((text) => /\p{L}{2}/u.test(text))
}

it('recognizes fixed text', () => {
  expect(fixedContent('<template><p v-if="a > b">Hallo {{ name }}</p></template>')).toEqual(['Hallo'])
})

it.each(TRANSLATED)('%s has no fixed text between its tags', (file) => {
  expect(fixedContent(sources[file])).toEqual([])
})

it.each(TRANSLATED)('%s has no fixed text in its attributes', (file) => {
  expect(sources[file], 'file exists').toBeTypeOf('string')
  expect((sources[file].match(FIXED_TEXT) ?? []).filter((text) => /\p{L}{2}/u.test(text.replace(/^[^"]*/, '').replace(NAMES, '')))).toEqual([])
})
