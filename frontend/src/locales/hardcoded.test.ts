import { expect, it } from 'vitest'

// names that are the same in every language, and icons
const NAMES = /movie_nfo_lib|\/media|\bmdi-[\w-]+|\b(?:Avior-tools|Deutsch|English|DE|EN|Scan|Apply|Undo|Merge|Collapse|YAML|lib)\b|\b\w+\.(?:txt|yaml)\b/g

const sources = import.meta.glob<string>('../**/*.vue', {
  query: '?raw', import: 'default', eager: true,
})
const FILES = Object.keys(sources)
// unbound attributes only: `:label="…"` is code
const FIXED_TEXT = /\s(?:label|hint|placeholder|title|aria-label)="[^"]*\p{L}{2}[^"]*"/gu

/** Text between tags that does not come from an expression. */
function fixedContent(source: string): string[] {
  const template = source.slice(source.indexOf('<template>'), source.lastIndexOf('</template>'))
  return template
    .replace(/<!--[\s\S]*?-->/g, '')
    .replace(/\{\{[\s\S]*?\}\}/g, '')
    // examples of the search syntax
    .replace(/<code>[^<]*<\/code>/g, '')
    // tags, with `>` allowed inside quoted attribute values
    .replace(/<\/?[\w-]+(?:"[^"]*"|[^">])*>/g, '\n')
    .replace(NAMES, '')
    .split('\n').map((text) => text.trim()).filter((text) => /\p{L}{2}/u.test(text))
}

it('reads every page', () => {
  expect(FILES).toContain('../views/MoveTranscodedAuditView.vue')
  expect(FILES).toContain('../App.vue')
})

it('recognizes fixed text', () => {
  expect(fixedContent('<template><p v-if="a > b">Hallo {{ name }}</p></template>')).toEqual(['Hallo'])
})

it.each(FILES)('%s has no fixed text between its tags', (file) => {
  expect(fixedContent(sources[file])).toEqual([])
})

it.each(FILES)('%s has no fixed text in its attributes', (file) => {
  expect((sources[file].match(FIXED_TEXT) ?? []).filter((text) => /\p{L}{2}/u.test(text.replace(/^[^"]*/, '').replace(NAMES, '')))).toEqual([])
})
