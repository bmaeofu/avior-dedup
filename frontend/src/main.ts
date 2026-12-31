import { createApp } from 'vue'
import '@mdi/font/css/materialdesignicons.css'

import App from './App.vue'
import router from './router'
import { i18n } from './i18n'
import { vuetify } from './vuetify'
// last, so that it wins over the styles of Vuetify
import './styles.css'

const app = createApp(App)
app.use(i18n)
app.use(vuetify)
app.use(router)
app.mount('#app')
