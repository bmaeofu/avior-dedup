<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useAddRating } from '../composables/useAddRating'
import type { RunHistoryEntry } from '../types'

const router = useRouter()
const { retry } = useAddRating()

const runs = ref<RunHistoryEntry[]>([])
const loading = ref(true)
const error = ref<string | null>(null)
const busyId = ref<number | null>(null)
let timer: number | null = null

async function load() {
  error.value = null
  try {
    const res = await fetch('/api/history?module=add_rating')
    if (!res.ok) throw new Error(`HTTP ${res.status}`)
    const data: { runs: RunHistoryEntry[] } = await res.json()
    runs.value = data.runs
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Läufe konnten nicht geladen werden.'
  } finally {
    loading.value = false
  }
}

function param(run: RunHistoryEntry, key: string): string {
  const value = run.params[key]
  return typeof value === 'string' ? value : ''
}

function flagsOf(run: RunHistoryEntry): string {
  const value = run.params.flags
  return Array.isArray(value) ? value.join(' ') : ''
}

function statusColor(status: string): string {
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'error'
  if (status === 'cancelled') return 'warning'
  return 'info'
}

async function repeat(run: RunHistoryEntry) {
  busyId.value = run.id
  error.value = null
  try {
    const jobId = await retry(run.id)
    router.push(`/addrating/runs/${jobId}`)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Der Lauf konnte nicht wiederholt werden.'
  } finally {
    busyId.value = null
  }
}

onMounted(() => {
  void load()
  timer = window.setInterval(() => {
    void load()
  }, 5000)
})

onUnmounted(() => {
  if (timer !== null) window.clearInterval(timer)
})
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Add-Rating-Läufe</v-card-title>
      <v-card-subtitle>Alle Läufe mit Status und Parametern.</v-card-subtitle>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>

      <div class="d-flex align-center mb-3">
        <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" :loading="loading" @click="load">
          Aktualisieren
        </v-btn>
      </div>

      <div v-if="!loading && runs.length === 0" class="text-medium-emphasis">
        Noch keine Läufe.
      </div>

      <v-table v-else density="compact">
        <thead>
          <tr>
            <th>ID</th>
            <th>Quelle</th>
            <th>Output</th>
            <th>Status</th>
            <th>Erstellt</th>
            <th>Flags</th>
            <th>Wiederholen</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="run in runs" :key="run.id">
            <td>
              <router-link class="text-decoration-none" :to="`/addrating/runs/${run.id}`">
                #{{ run.id }}
              </router-link>
            </td>
            <td class="text-truncate" style="max-width: 260px;">{{ param(run, 'source_dir') }}</td>
            <td class="text-truncate" style="max-width: 220px;">{{ param(run, 'output_file') }}</td>
            <td>
              <v-chip :color="statusColor(run.status)" size="small" variant="tonal">{{ run.status }}</v-chip>
            </td>
            <td class="text-no-wrap">{{ run.created_at }}</td>
            <td>
              <code class="params-cell">{{ flagsOf(run) }}</code>
            </td>
            <td>
              <v-btn
                size="small"
                variant="tonal"
                prepend-icon="mdi-repeat"
                :loading="busyId === run.id"
                :disabled="run.status === 'running'"
                @click="repeat(run)"
              >
                Wiederholen
              </v-btn>
            </td>
          </tr>
        </tbody>
      </v-table>
    </v-card-text>
  </v-card>
</template>

<style scoped>
.params-cell {
  display: block;
  max-width: 420px;
  white-space: normal;
  word-break: break-word;
  font-size: 0.75rem;
  line-height: 1.35;
  color: rgba(var(--v-theme-on-surface), 0.8);
}
</style>
