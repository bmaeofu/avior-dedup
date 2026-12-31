<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { MODULES } from '../moduleNav'

const route = useRoute()
const { t } = useI18n()

const mod = computed(() => MODULES[route.meta.module ?? ''] ?? null)

/** Longest matching item path: '/addrating/runs/12' keeps 'Runs' active. */
const activeTab = computed(() => {
  if (!mod.value) return ''
  let best = ''
  for (const item of mod.value.items) {
    if (
      route.path === item.to ||
      (item.to !== '/' && route.path.startsWith(item.to + '/'))
    ) {
      if (item.to.length > best.length) best = item.to
    }
  }
  return best
})
</script>

<template>
  <div v-if="mod">
    <div class="d-flex align-baseline flex-wrap module-head mb-2">
      <h1 class="page-title">{{ mod.label }}</h1>
      <span class="text-body-2 text-medium-emphasis">{{ t(mod.subtitleKey) }}</span>
    </div>

    <v-tabs :model-value="activeTab" color="primary" density="compact" class="mb-4">
      <!-- real router links (middle-click, open-in-tab). `exact` turns off the
           link's own prefix matching, which would also select the module
           landing tab on every sub-page (e.g. /scraper/genres); activeTab
           decides, also for pages without a tab (e.g. /scraper/runs/12) -->
      <v-tab
        v-for="item in mod.items"
        :key="item.to"
        :to="item.to"
        exact
        :value="item.to"
        :prepend-icon="item.icon"
        :class="{ 'text-primary': item.to === activeTab }"
      >
        {{ t(item.titleKey) }}
      </v-tab>
    </v-tabs>

    <router-view />
  </div>
  <router-view v-else />
</template>

<style scoped>
.module-head {
  column-gap: 12px;
}
</style>
