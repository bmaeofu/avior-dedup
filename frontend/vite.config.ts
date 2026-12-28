import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'
import vuetify from 'vite-plugin-vuetify'

export default defineConfig({
  plugins: [
    vue(),
    vuetify({ autoImport: true }),
  ],
  test: {
    environment: 'happy-dom',
    setupFiles: ['./src/test/setup.ts'],
    // Vuetify imports CSS files, which Node cannot load on its own
    server: { deps: { inline: ['vuetify'] } },
  },
  server: {
    proxy: {
      '/api/addrating/ws': {
        target: 'http://127.0.0.1:8642',
        ws: true,
      },
      '/api/movetranscoded/ws': {
        target: 'http://127.0.0.1:8642',
        ws: true,
      },
      '/api/scraper/ws': {
        target: 'http://127.0.0.1:8642',
        ws: true,
      },
      '/api/searchmove/ws': {
        target: 'http://127.0.0.1:8642',
        ws: true,
      },
      '/api/ws': {
        target: 'http://127.0.0.1:8642',
        ws: true,
      },
      '/api': {
        target: 'http://127.0.0.1:8642',
      },
    },
  },
})
