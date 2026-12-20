<script setup lang="ts">
import { computed } from 'vue'
import { useRoute } from 'vue-router'
import { MODULES } from '../moduleNav'

const route = useRoute()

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
    <div class="d-flex align-baseline flex-wrap ga-3 mb-2">
      <h2 class="text-h6">{{ mod.label }}</h2>
      <span class="text-body-2 text-medium-emphasis">{{ mod.subtitle }}</span>
    </div>

    <v-tabs :model-value="activeTab" color="primary" density="compact" class="mb-4">
      <!-- real router links (middle-click, open-in-tab) while the explicit
           model-value keeps the longest-prefix active logic: router-link's
           own prefix matching would mark the module landing tab active on
           every sub-page (e.g. /scraper/genres) -->
      <v-tab
        v-for="item in mod.items"
        :key="item.to"
        :to="item.to"
        :value="item.to"
        :prepend-icon="item.icon"
        class="text-none"
      >
        {{ item.title }}
      </v-tab>
    </v-tabs>

    <router-view />
  </div>
  <router-view v-else />
</template>
