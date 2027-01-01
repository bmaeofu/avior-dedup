<script setup lang="ts">
import { computed, ref, watch, watchEffect, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { useI18n } from 'vue-i18n'
import { useDisplay, useTheme } from 'vuetify'
import { setLocale, type Locale } from './i18n'
import { MODULES } from './moduleNav'
import ConfirmDialog from './components/ConfirmDialog.vue'
import HelpDialog from './components/HelpDialog.vue'
import LlmBudgetsDialog from './components/LlmBudgetsDialog.vue'

const gitHash = import.meta.env.VITE_GIT_HASH || 'dev'
const libVersion = ref('')
const route = useRoute()
const { t, locale } = useI18n()
const theme = useTheme()

// module › page for the browser tab; the page itself shows both as title and tab
const crumb = computed(() => {
  const label = MODULES[route.meta.module ?? '']?.label
  return [label, route.meta.pageKey && t(route.meta.pageKey)].filter(Boolean).join(' › ')
})
watchEffect(() => {
  document.title = crumb.value ? `${crumb.value} – Avior-tools` : 'Avior-tools'
})
const drawerModules = Object.entries(MODULES).map(([key, mod]) => ({
  key,
  label: mod.label,
  icon: mod.icon,
  to: mod.items[0]?.to ?? '/',
}))
const { mobile, lgAndUp } = useDisplay()
const drawer = ref(!mobile.value)
// open where there is room, until the user decides otherwise
const storedCollapsed = localStorage.getItem('navCollapsed')
const collapsed = ref(storedCollapsed === null ? !lgAndUp.value : storedCollapsed === 'true')
watch(collapsed, (value) => localStorage.setItem('navCollapsed', String(value)))
// on a phone the drawer covers the page, so it always shows the module names
const rail = computed(() => collapsed.value && !mobile.value)

function toggleNavigation() {
  if (mobile.value) drawer.value = !drawer.value
  else collapsed.value = !collapsed.value
}

type ThemeMode = 'auto' | 'light' | 'dark'
const THEME_MODES: ThemeMode[] = ['auto', 'light', 'dark']
// a stored value from an older build (or manual tampering) must not pin an
// invalid theme name — fall back to 'auto'
const storedMode = localStorage.getItem('themeMode') as ThemeMode | null
const themeMode = ref<ThemeMode>(
  storedMode && THEME_MODES.includes(storedMode) ? storedMode : 'auto')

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
    <v-app-bar density="compact" elevation="0" border="b">
      <v-app-bar-nav-icon :aria-label="t('shell.toggleNavigation')" @click="toggleNavigation" />
      <div class="pl-1 app-name text-truncate">Avior-tools</div>
      <v-spacer />
      <!-- no room next to the language switch on a phone -->
      <span v-if="!mobile" class="text-caption text-medium-emphasis mr-2">
        {{ gitHash }}<template v-if="libVersion"> · lib {{ libVersion }}</template>
      </span>
      <LlmBudgetsDialog />
      <v-btn-toggle
        :model-value="locale"
        mandatory
        divided
        density="compact"
        variant="text"
        class="mr-1 flex-shrink-0 language-switch"
        :aria-label="t('shell.language')"
        @update:model-value="setLocale($event as Locale)"
      >
        <v-btn value="de" size="small" lang="de" aria-label="Deutsch">DE</v-btn>
        <v-btn value="en" size="small" lang="en" aria-label="English">EN</v-btn>
      </v-btn-toggle>
      <v-btn
        :icon="themeIcon"
        :aria-label="t('shell.changeTheme')"
        @click="cycleTheme"
      />
    </v-app-bar>

    <v-navigation-drawer v-model="drawer" :rail="rail" width="224">
      <v-list nav density="compact">
        <v-list-item
          v-for="mod in drawerModules"
          :key="mod.key"
          :prepend-icon="mod.icon"
          :title="mod.label"
          :to="mod.to"
          :active="route.meta.module === mod.key"
          color="primary"
        >
          <v-tooltip activator="parent" :disabled="!rail" :text="mod.label" />
        </v-list-item>
      </v-list>
    </v-navigation-drawer>

    <v-main>
      <v-container fluid class="page">
        <router-view />
      </v-container>
    </v-main>

    <ConfirmDialog />
    <HelpDialog />
  </v-app>
</template>

<style scoped>
.app-name {
  min-width: 0;
  font-weight: 600;
}
/* longer lines are hard to follow; tables still have room */
.page {
  max-width: 1360px;
  margin: 0;
}
.language-switch {
  overflow: hidden;
}
</style>
