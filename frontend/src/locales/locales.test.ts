import { afterEach, describe, expect, it } from 'vitest'
import { useConfirm } from '../composables/useConfirm'
import { i18n, setLocale } from '../i18n'
import { confirmStart } from '../lib/confirmRules'
import { MODULES } from '../moduleNav'
import router from '../router'

const sources = import.meta.glob<string>('../**/*.{vue,ts}', {
  query: '?raw', import: 'default', eager: true,
})
const usedKeys = Object.entries(sources)
  .filter(([file]) => !file.endsWith('.test.ts'))
  .flatMap(([, code]) => [...code.matchAll(/'((?:action|addrating|common|confirm|dedup|form|list|nav|notFound|path|progress|run|searchmove|scraper|shell|subtitle|transcoded)\.[\w.]+)'/g)].map((match) => match[1]))

const keys = [...new Set([
  ...Object.values(MODULES).flatMap((mod) => [mod.subtitleKey, ...mod.items.map((item) => item.titleKey)]),
  ...router.getRoutes().flatMap((route) => route.meta.pageKey ?? []),
  ...usedKeys,
])]

afterEach(() => setLocale('de'))

describe('translations', () => {
  it('covers navigation and components', () => {
    expect(keys).toContain('nav.ignoredDirs')
    expect(keys).toContain('run.reconnecting')
  })
  it.each(keys)('%s exists in both languages', (key) => {
    expect(i18n.global.te(key, 'de')).toBe(true)
    expect(i18n.global.te(key, 'en')).toBe(true)
  })
})

it('asks in the selected language', async () => {
  setLocale('en')
  const { current, settle } = useConfirm()
  const answer = confirmStart('searchmove', 'delete', { source: '/a' })
  expect(current.value!.confirmLabel).toBe('Delete')
  expect(current.value!.details).toEqual([{ label: 'Source', value: '/a' }])
  settle(false)
  await answer
})
