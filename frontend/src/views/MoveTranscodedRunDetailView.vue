<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import { confirmStart } from '../lib/confirmRules'
import { useRunDetailStream } from '../composables/useRunDetailStream'

const route = useRoute()
const router = useRouter()
const { loadRun, cancel, retry, streamRun } = useMoveTranscoded()

const busy = ref(false)
const logRef = ref<HTMLElement | null>(null)

const runId = computed(() => Number(route.params.id))
const { run, lines, error } = useRunDetailStream(runId, loadRun, streamRun)
const isRunning = computed(() => run.value?.status === 'running')

function param(key: string): string {
  const value = run.value?.params[key]
  return typeof value === 'string' ? value : ''
}

function flagsText(): string {
  const value = run.value?.params.flags
  return Array.isArray(value) ? value.join(' ') : ''
}

function statusColor(status: string): string {
  if (status === 'completed') return 'success'
  if (status === 'failed') return 'error'
  if (status === 'cancelled') return 'warning'
  return 'info'
}

function formatDate(value: string | null | undefined): string {
  if (!value) return '-'
  const date = new Date(value.replace(' ', 'T'))
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString('de-DE')
}

function scrollToBottom() {
  const element = logRef.value
  if (element) element.scrollTop = element.scrollHeight
}

async function doCancel() {
  busy.value = true
  error.value = null
  try {
    await cancel(runId.value)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Der Lauf konnte nicht abgebrochen werden.'
  } finally {
    busy.value = false
  }
}

async function doRetry() {
  if (!run.value || !(await confirmStart('move_transcoded', run.value.mode, run.value.params))) return
  busy.value = true
  error.value = null
  try {
    const jobId = await retry(runId.value)
    router.push(`/movetranscoded/runs/${jobId}`)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Der Lauf konnte nicht wiederholt werden.'
  } finally {
    busy.value = false
  }
}

watch(
  () => lines.value.length,
  async () => {
    await nextTick()
    scrollToBottom()
  },
)
</script>

<template>
  <v-card>
    <v-card-item>
      <div class="d-flex align-center flex-wrap ga-2">
        <div>
          <v-card-title class="text-none">Lauf #{{ runId }}</v-card-title>
          <v-card-subtitle>Ausführung und Ausgabe</v-card-subtitle>
        </div>
        <v-spacer />
        <v-btn
          v-if="isRunning"
          color="error"
          variant="tonal"
          size="small"
          :loading="busy"
          @click="doCancel"
        >
          Lauf abbrechen
        </v-btn>
        <v-btn
          v-else-if="run"
          color="primary"
          variant="tonal"
          size="small"
          prepend-icon="mdi-repeat"
          :loading="busy"
          @click="doRetry"
        >
          Mit gleichen Parametern erneut starten
        </v-btn>
      </div>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>

      <div v-if="run" class="mb-4">
        <v-table density="compact">
          <tbody>
            <tr>
              <th style="width: 190px;">Status</th>
              <td>
                <v-chip :color="statusColor(run.status)" size="small" variant="tonal">{{ run.status }}</v-chip>
              </td>
            </tr>
            <tr>
              <th>Kind</th>
              <td>{{ run.mode }}</td>
            </tr>
            <tr>
              <th>Nur Gruppen</th>
              <td>{{ param('only') || '-' }}</td>
            </tr>
            <tr>
              <th>Undo-Datei</th>
              <td class="path-cell">{{ param('undo_file') || '-' }}</td>
            </tr>
            <tr>
              <th>Aufrufparameter</th>
              <td><code class="flags-cell">{{ flagsText() || 'Keine' }}</code></td>
            </tr>
            <tr>
              <th>Gestartet</th>
              <td>{{ formatDate(run.created_at) }}</td>
            </tr>
            <tr>
              <th>Beendet</th>
              <td>{{ formatDate(run.finished_at) }}</td>
            </tr>
          </tbody>
        </v-table>
      </div>
      <div v-else class="text-medium-emphasis">Lauf wird geladen …</div>

      <div class="text-subtitle-2 text-medium-emphasis mb-2">Ausgabe</div>
      <v-sheet border>
        <pre ref="logRef" class="movetranscoded-log">{{ lines.length > 0 ? lines.join('\n') : 'Noch keine Ausgabe.' }}</pre>
      </v-sheet>

      <div class="mt-3">
        <router-link class="text-decoration-none" to="/movetranscoded/runs">Zurück zu den Läufen</router-link>
      </div>
    </v-card-text>
  </v-card>
</template>

<style scoped>
.movetranscoded-log {
  max-height: 60vh;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 0.8rem;
  margin: 0;
  padding: 12px;
}
.path-cell {
  word-break: break-all;
}
.flags-cell {
  word-break: break-word;
}
</style>
