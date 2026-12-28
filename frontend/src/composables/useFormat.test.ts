import { afterEach, expect, it } from 'vitest'
import { mountApp } from '../test/mount'
import { setLocale, type Locale } from '../i18n'
import { useFormat } from './useFormat'

afterEach(() => setLocale('de'))

async function format(locale: Locale) {
  let result!: ReturnType<typeof useFormat>
  await mountApp({ setup() { result = useFormat(); return () => null } })
  setLocale(locale)
  return result
}
const plain = (text: string) => text.replace(/[\u202f\u00a0]/g, ' ')

it.each([
  ['de', '28.12.2026, 16:53:38'],
  ['en', '12/28/2026, 4:53:38 PM'],
] as const)('%s shows the server time without converting it', async (locale, expected) => {
  expect(plain((await format(locale)).dateTime('2026-12-28 16:53:38'))).toBe(expected)
})

it('shows a dash without a date and keeps unreadable values', async () => {
  const { dateTime } = await format('de')
  expect(dateTime(null)).toBe('–')
  expect(dateTime('gestern')).toBe('gestern')
})

it.each([['de', '12.345'], ['en', '12,345']] as const)('%s groups digits', async (locale, expected) => {
  expect((await format(locale)).number(12345)).toBe(expected)
})

it.each([['de', '1,50 GB'], ['en', '1.50 GB']] as const)('%s shows sizes', async (locale, expected) => {
  const { fileSize } = await format(locale)
  expect(fileSize(1.5 * 1024 ** 3)).toBe(expected)
  expect(fileSize(12)).toBe('12 B')
})
