<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import PageCard from '../components/PageCard.vue'
import { readJson } from '../lib/api'
import { runPath } from '../lib/modules'

interface ResultEntry {
  run_id: number
  line: string
}

const { t } = useI18n()
const results = ref<ResultEntry[]>([])
const loading = ref(true)
const error = ref<string | null>(null)

async function load() {
  loading.value = true
  error.value = null
  try {
    const res = await fetch('/api/scraper/results')
    results.value = (await readJson<{ results: ResultEntry[] }>(res)).results
  } catch (e) {
    error.value = t('common.loadFailed', { reason: e instanceof Error ? e.message : String(e) })
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<template>
  <PageCard :title="t('nav.results')" :subtitle="t('scraper.results.subtitle')" :error="error">
    <template #actions>
      <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" :loading="loading" @click="load">
        {{ t('run.refresh') }}
      </v-btn>
    </template>

    <v-table v-if="results.length > 0">
      <thead>
        <tr>
          <th class="run-cell">{{ t('scraper.results.run') }}</th>
          <th>{{ t('scraper.results.line') }}</th>
        </tr>
      </thead>
      <tbody>
        <tr v-for="(result, index) in results" :key="`${result.run_id}-${index}`">
          <td>
            <router-link class="text-primary" :to="runPath('scraper', result.run_id)">#{{ result.run_id }}</router-link>
          </td>
          <td><code class="result-cell">{{ result.line }}</code></td>
        </tr>
      </tbody>
    </v-table>
    <div v-else-if="loading" class="text-medium-emphasis">{{ t('scraper.results.loading') }}</div>
    <div v-else-if="!error" class="text-medium-emphasis">{{ t('scraper.results.empty') }}</div>
  </PageCard>
</template>

<style scoped>
.run-cell {
  width: 80px;
}
.result-cell {
  display: block;
  white-space: normal;
  word-break: break-word;
  font-size: 0.8rem;
}
</style>
