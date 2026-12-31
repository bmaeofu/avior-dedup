import { createVuetify } from 'vuetify'
import { aliases, mdi } from 'vuetify/iconsets/mdi'
import { createVueI18nAdapter } from 'vuetify/locale/adapters/vue-i18n'
import { useI18n } from 'vue-i18n'
import * as components from 'vuetify/components'
import * as directives from 'vuetify/directives'
import 'vuetify/styles'
import { i18n } from './i18n'

// Every form field looks the same; views only state deliberate exceptions.
const FIELD = { variant: 'outlined', density: 'compact' } as const

export const vuetify = createVuetify({
  components,
  directives,
  locale: {
    adapter: createVueI18nAdapter({ i18n, useI18n }),
  },
  defaults: {
    VTextField: FIELD,
    VTextarea: FIELD,
    VSelect: FIELD,
    VCombobox: FIELD,
    VCheckbox: { density: 'compact' },
    VTable: { density: 'compact' },
    VCard: { variant: 'flat', border: true, rounded: 'lg' },
    VBtn: { class: 'text-none' },
    VTab: { class: 'text-none' },
  },
  icons: {
    defaultSet: 'mdi',
    aliases,
    sets: { mdi },
  },
  theme: {
    defaultTheme: 'dark',
    themes: {
      light: {
        dark: false,
        colors: {
          background: '#F2F4F7',
          surface: '#FFFFFF',
          'on-background': '#1B2229',
          'on-surface': '#1B2229',
          primary: '#0F5EA8',
          'on-primary': '#FFFFFF',
          info: '#0F5EA8',
          success: '#1F6B3A',
          warning: '#8A4B00',
          'on-warning': '#FFFFFF',
          error: '#B3261E',
          'on-error': '#FFFFFF',
        },
        variables: { 'medium-emphasis-opacity': 0.74, 'border-opacity': 0.16 },
      },
      dark: {
        dark: true,
        colors: {
          background: '#101418',
          surface: '#1A2026',
          'on-background': '#E4E9EE',
          'on-surface': '#E4E9EE',
          primary: '#7DB8F0',
          'on-primary': '#06213A',
          info: '#7DB8F0',
          success: '#7FCB98',
          warning: '#F0B35C',
          'on-warning': '#2E1C00',
          error: '#FF9A90',
          'on-error': '#3B0905',
        },
        variables: { 'medium-emphasis-opacity': 0.74, 'border-opacity': 0.16 },
      },
    },
  },
})
