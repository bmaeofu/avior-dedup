<script setup lang="ts">
import { ref, watch, onMounted } from 'vue'
import { useTheme } from 'vuetify'

const gitHash = import.meta.env.VITE_GIT_HASH || 'dev'
const libVersion = ref('')
const theme = useTheme()
const drawer = ref(true)
const rail = ref(true)

type ThemeMode = 'auto' | 'light' | 'dark'
const themeMode = ref<ThemeMode>((localStorage.getItem('themeMode') as ThemeMode) ?? 'auto')

const mediaQuery = window.matchMedia('(prefers-color-scheme: dark)')

function applyTheme() {
  if (themeMode.value === 'auto') {
    theme.global.name.value = mediaQuery.matches ? 'dark' : 'light'
  } else {
    theme.global.name.value = themeMode.value
  }
}

function cycleTheme() {
  const modes: ThemeMode[] = ['auto', 'light', 'dark']
  const next = modes[(modes.indexOf(themeMode.value) + 1) % modes.length]
  themeMode.value = next
}

const themeIcon = ref('')
function updateIcon() {
  if (themeMode.value === 'auto') themeIcon.value = 'mdi-theme-light-dark'
  else if (themeMode.value === 'light') themeIcon.value = 'mdi-weather-sunny'
  else themeIcon.value = 'mdi-weather-night'
}

watch(themeMode, () => {
  localStorage.setItem('themeMode', themeMode.value)
  applyTheme()
  updateIcon()
})

mediaQuery.addEventListener('change', () => {
  if (themeMode.value === 'auto') applyTheme()
})

onMounted(() => {
  applyTheme()
  updateIcon()
  void fetch('/api/version')
    .then((res) => (res.ok ? res.json() : null))
    .then((data: { movie_nfo_lib?: string | null } | null) => {
      libVersion.value = data?.movie_nfo_lib ?? ''
    })
    .catch(() => {
      // Version info is display-only.
    })
})
</script>

<template>
  <v-app>
    <v-app-bar density="compact" elevation="2">
      <v-app-bar-nav-icon @click="rail = !rail" />
      <v-app-bar-title>Avior-tools</v-app-bar-title>
      <v-spacer />
      <span class="text-caption text-medium-emphasis mr-2">
        {{ gitHash }}<template v-if="libVersion"> · lib {{ libVersion }}</template>
      </span>
      <v-btn
        :icon="themeIcon"
        @click="cycleTheme"
      />
    </v-app-bar>

    <v-navigation-drawer v-model="drawer" :rail="rail">
      <v-list nav density="compact">
        <v-list-subheader v-show="!rail">Dedup</v-list-subheader>
        <v-list-item
          prepend-icon="mdi-magnify-scan"
          title="Scan"
          to="/"
        />
        <v-list-item
          prepend-icon="mdi-cog"
          title="Settings"
          to="/config"
        />
        <v-list-item
          prepend-icon="mdi-history"
          title="History"
          to="/history"
        />

        <v-divider class="my-1" />

        <v-list-subheader v-show="!rail">Search & Move</v-list-subheader>
        <v-list-item
          prepend-icon="mdi-file-search"
          title="Search"
          to="/searchmove"
        />
        <v-list-item
          prepend-icon="mdi-cog"
          title="Settings"
          to="/searchmove/config"
        />
        <v-list-item
          prepend-icon="mdi-history"
          title="History"
          to="/searchmove/history"
        />

        <v-divider class="my-1" />

        <v-list-subheader v-show="!rail">Add Rating</v-list-subheader>
        <v-list-item
          prepend-icon="mdi-star-plus"
          title="New run"
          to="/addrating"
        />
        <v-list-item
          prepend-icon="mdi-format-list-bulleted"
          title="Runs"
          to="/addrating/runs"
        />

        <v-divider class="my-1" />

        <v-list-subheader v-show="!rail">Scraper</v-list-subheader>
        <v-list-item
          prepend-icon="mdi-file-document-plus"
          title="New run"
          to="/scraper"
        />
        <v-list-item
          prepend-icon="mdi-format-list-bulleted"
          title="Runs"
          to="/scraper/runs"
        />
        <v-list-item
          prepend-icon="mdi-format-list-checks"
          title="Results"
          to="/scraper/results"
        />
        <v-list-item
          prepend-icon="mdi-tag-multiple"
          title="Genres"
          to="/scraper/genres"
        />
        <v-list-item
          prepend-icon="mdi-folder-remove"
          title="Ignored dirs"
          to="/scraper/ignored-dirs"
        />

        <v-divider class="my-1" />

        <v-list-subheader v-show="!rail">Move Transcoded</v-list-subheader>
        <v-list-item
          prepend-icon="mdi-swap-horizontal"
          title="New run"
          to="/movetranscoded"
        />
        <v-list-item
          prepend-icon="mdi-format-list-bulleted"
          title="Runs"
          to="/movetranscoded/runs"
        />
        <v-list-item
          prepend-icon="mdi-file-tree"
          title="Plan"
          to="/movetranscoded/plan"
        />
        <v-list-item
          prepend-icon="mdi-folder-multiple"
          title="Duplicates"
          to="/movetranscoded/duplicates"
        />
        <v-list-item
          prepend-icon="mdi-cog"
          title="Config"
          to="/movetranscoded/config"
        />
      </v-list>
    </v-navigation-drawer>

    <v-main>
      <v-container fluid>
        <router-view />
      </v-container>
    </v-main>
  </v-app>
</template>

