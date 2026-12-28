import { createI18n } from 'vue-i18n'
import { de as vuetifyDe, en as vuetifyEn } from 'vuetify/locale'
import de from './locales/de'
import en from './locales/en'

export type Locale = 'de' | 'en'

const STORAGE_KEY = 'locale'

/** A valid stored choice wins, then the browser language; default is English. */
export function detectLocale(stored: string | null, browserLanguage: string): Locale {
  if (stored === 'de' || stored === 'en') return stored
  return /^de\b/i.test(browserLanguage) ? 'de' : 'en'
}

const initial = detectLocale(localStorage.getItem(STORAGE_KEY), navigator.language)

export const i18n = createI18n({
  legacy: false,
  locale: initial as string,
  fallbackLocale: 'de' as string,
  messages: {
    // Vuetify looks its own texts up under $vuetify
    de: { ...de, $vuetify: vuetifyDe },
    en: { ...en, $vuetify: vuetifyEn },
  },
})
document.documentElement.lang = initial

export function setLocale(locale: Locale) {
  i18n.global.locale.value = locale
  localStorage.setItem(STORAGE_KEY, locale)
  document.documentElement.lang = locale
}
