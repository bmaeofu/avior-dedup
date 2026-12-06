<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import type { MoveTranscodedKind, MoveTranscodedReport } from '../types'

const router = useRouter()
const { start, loadMergeReport, loadCollapseReport } = useMoveTranscoded()

const only = ref('')
const mergeReport = ref<MoveTranscodedReport | null>(null)
const collapseReport = ref<MoveTranscodedReport | null>(null)
const error = ref<string | null>(null)
const message = ref<string | null>(null)
const busy = ref(false)

async function refreshReports() {
  try {
    mergeReport.value = await loadMergeReport()
  } catch {
    // No merge run yet.
  }
  try {
    collapseReport.value = await loadCollapseReport()
  } catch {
    // No collapse run yet.
  }
}

async function run(kind: MoveTranscodedKind, label: string) {
  if (!window.confirm(`Soll die Aktion „${label}“ tatsächlich ausgeführt werden?`)) return
  busy.value = true
  error.value = null
  message.value = null
  try {
    const payload = kind.startsWith('merge') && only.value.trim() ? { only: only.value.trim() } : undefined
    const jobId = await start(kind, payload)
    message.value = `${label} gestartet`
    await router.push(`/movetranscoded/runs/${jobId}`)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Der Lauf konnte nicht gestartet werden.'
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void refreshReports()
})
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Duplikate (case-Varianten)</v-card-title>
      <v-card-subtitle>Verzeichnisse zusammenführen und Episoden-Ordner auflösen.</v-card-subtitle>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-alert type="info" variant="tonal" class="mb-4">
        Merge und Collapse arbeiten nur auf dem case-sensitiven Dateisystem des Containers.
        Über SMB/Windows bricht der Lauf ab, ohne etwas zu verändern.
      </v-alert>

      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <v-alert v-if="message" type="success" variant="tonal" class="mb-3">{{ message }}</v-alert>

      <v-text-field
        v-model="only"
        label="Nur diese Gruppe(n) — kommagetrennt (optional)"
        hint="Empfehlung: erst eine Gruppe testen, dann den Rest"
        persistent-hint
        density="compact"
        clearable
        style="max-width: 620px;"
      />

      <div class="d-flex flex-wrap ga-2 mt-6 mb-6">
        <v-btn variant="tonal" :disabled="busy" @click="run('merge_check', 'Merge prüfen (Dry-Run)')">
          Merge prüfen (Dry-Run)
        </v-btn>
        <v-btn color="warning" variant="tonal" :disabled="busy" @click="run('merge_apply', 'Merge anwenden')">
          Merge anwenden
        </v-btn>
        <v-btn variant="tonal" :disabled="busy" @click="run('collapse_check', 'Collapse prüfen (Dry-Run)')">
          Collapse prüfen (Dry-Run)
        </v-btn>
        <v-btn color="warning" variant="tonal" :disabled="busy" @click="run('collapse_apply', 'Collapse anwenden')">
          Collapse anwenden
        </v-btn>
        <v-btn variant="tonal" prepend-icon="mdi-refresh" @click="refreshReports">Berichte neu laden</v-btn>
      </div>

      <div class="text-subtitle-2 text-medium-emphasis mb-2">Letzter Merge-Lauf</div>
      <div class="text-body-2 mb-2">
        <span v-if="mergeReport && mergeReport.summary">{{ mergeReport.summary.trim() }}</span>
        <span v-else class="text-medium-emphasis">Noch kein Merge-Bericht.</span>
      </div>
      <v-sheet border class="mb-6">
        <pre class="mt-report">{{ mergeReport?.report || 'Noch keine Ausgabe.' }}</pre>
      </v-sheet>

      <div class="text-subtitle-2 text-medium-emphasis mb-2">Letzter Collapse-Lauf</div>
      <div class="text-body-2 mb-2">
        <span v-if="collapseReport && collapseReport.summary">{{ collapseReport.summary.trim() }}</span>
        <span v-else class="text-medium-emphasis">Noch kein Collapse-Bericht.</span>
      </div>
      <v-sheet border>
        <pre class="mt-report">{{ collapseReport?.report || 'Noch keine Ausgabe.' }}</pre>
      </v-sheet>
    </v-card-text>
  </v-card>
</template>

<style scoped>
.mt-report {
  max-height: 50vh;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 0.8rem;
  margin: 0;
  padding: 12px;
}
</style>
