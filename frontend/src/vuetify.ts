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
          primary: '#1976D2',
          secondary: '#424242',
          accent: '#82B1FF',
        },
      },
      dark: {
        dark: true,
        colors: {
          primary: '#2196F3',
          secondary: '#424242',
          accent: '#FF4081',
        },
      },
    },
  },
})
