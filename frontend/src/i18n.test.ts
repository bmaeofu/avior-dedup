import { expect, it } from 'vitest'
import { detectLocale, i18n, setLocale } from './i18n'

it.each([
  [null, 'de-DE', 'de'],
  [null, 'de', 'de'],
  [null, 'en-US', 'en'],
  [null, 'fr-FR', 'en'],
  ['en', 'de-DE', 'en'],
  ['de', 'en-US', 'de'],
  ['xx', 'de-AT', 'de'],
])('stored %s with browser language %s gives %s', (stored, browser, expected) => {
  expect(detectLocale(stored, browser)).toBe(expected)
})

it('does not store the detected language as a choice', () => {
  expect(localStorage.getItem('locale')).toBeNull()
  expect(document.documentElement.lang).toBe(i18n.global.locale.value)
})

it('setLocale switches, stores the choice and sets the page language', () => {
  setLocale('de')
  setLocale('en')
  expect(localStorage.getItem('locale')).toBe('en')
  expect(document.documentElement.lang).toBe('en')
  expect(i18n.global.locale.value).toBe('en')
})
