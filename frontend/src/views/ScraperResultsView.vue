<script setup lang="ts">
import { onMounted, ref } from 'vue'

interface ResultEntry {
  run_id: number
  line: string
}

const results = ref<ResultEntry[]>([])
const loading = ref(true)
const error = ref<string | null>(null)

async function load() {
  error.value = null
  try {
    const res = await fetch('/api/scraper/results')
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data: { results: ResultEntry[] } = await res.json()
    results.value = data.results
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Ergebnisse konnten nicht geladen werden.'
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  void load()
})
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Scraper-Ergebnisse</v-card-title>
      <v-card-subtitle>NFO-Erstellung, Fehlschläge und Zusammenfassungen.</v-card-subtitle>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>

      <div class="d-flex align-center mb-3">
        <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" :loading="loading" @click="load">
          Aktualisieren
        </v-btn>
      </div>

      <div v-if="!loading && results.length === 0" class="text-medium-emphasis">
        Noch keine Ergebnisse.
      </div>

      <v-table v-else density="compact">
        <thead>
          <tr>
            <th style="width: 120px;">Lauf</th>
            <th>Zeile</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="(result, index) in results" :key="`${result.run_id}-${index}`">
            <td>
              <router-link class="text-decoration-none" :to="`/scraper/runs/${result.run_id}`">
                #{{ result.run_id }}
              </router-link>
            </td>
            <td><code class="result-cell">{{ result.line }}</code></td>
          </tr>
        </tbody>
      </v-table>
    </v-card-text>
  </v-card>
</template>

<style scoped>
.result-cell {
  display: block;
  white-space: normal;
  word-break: break-word;
  font-size: 0.8rem;
}
</style>
