<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import { confirmStart } from '../lib/confirmRules'
import type {
  MoveTranscodedKind,
  MoveTranscodedReport,
  MoveTranscodedSingleMovieGroup,
} from '../types'

const router = useRouter()
const {
  start,
  loadMergeReport,
  loadCollapseReport,
  loadSingleMovieReport,
  loadSingleMovieGroups,
} = useMoveTranscoded()

const only = ref<string | null>('')
const mergeReport = ref<MoveTranscodedReport | null>(null)
const collapseReport = ref<MoveTranscodedReport | null>(null)
const singleMovieReport = ref<MoveTranscodedReport | null>(null)
const singleGroups = ref<MoveTranscodedSingleMovieGroup[]>([])
const selectedGroups = reactive<Record<string, boolean>>({})
const selectedTargets = reactive<Record<string, string>>({})
const loadingSingle = ref(false)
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
  try {
    singleMovieReport.value = await loadSingleMovieReport()
  } catch {
    // No single-movie run yet.
  }
}

async function refreshSingleGroups(useLlm = false) {
  loadingSingle.value = true
  error.value = null
  try {
    const groups = await loadSingleMovieGroups(useLlm)
    singleGroups.value = groups
    // reset stale state: drop selections/targets of groups that no longer
    // exist and adopt the fresh proposals — a reload must not keep old targets
    const ids = new Set(groups.map((group) => group.id))
    for (const key of Object.keys(selectedGroups)) {
      if (!ids.has(key)) delete selectedGroups[key]
    }
    for (const key of Object.keys(selectedTargets)) {
      if (!ids.has(key)) delete selectedTargets[key]
    }
    for (const group of groups) {
      if (!(group.id in selectedGroups)) selectedGroups[group.id] = false
      selectedTargets[group.id] = group.proposed_target
    }
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Die Einzel-Film-Ordner konnten nicht geladen werden.'
  } finally {
    loadingSingle.value = false
  }
}

async function applySingleMovieDirs() {
  const targets: Record<string, string> = {}
  for (const group of singleGroups.value) {
    if (!selectedGroups[group.id]) continue
    const target = (selectedTargets[group.id] || group.proposed_target).trim()
    if (!target) {
      error.value = `Bitte ein gemeinsames Zielverzeichnis für „${group.proposed_target}“ auswählen.`
      return
    }
    targets[group.id] = target
  }
  if (!Object.keys(targets).length) {
    error.value = 'Bitte mindestens eine Gruppe auswählen.'
    return
  }
  const label = 'Einzel-Film-Ordner zusammenfassen'
  if (!(await confirmStart('move_transcoded', 'single_movie_apply'))) return
  busy.value = true
  error.value = null
  message.value = null
  try {
    const jobId = await start('single_movie_apply', { targets })
    message.value = `${label} gestartet`
    await router.push(`/movetranscoded/runs/${jobId}`)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Der Lauf konnte nicht gestartet werden.'
  } finally {
    busy.value = false
  }
}

async function run(kind: MoveTranscodedKind, label: string) {
  // the server applies the filter to merge runs only; the clear button sets null
  const filter = kind.startsWith('merge') ? (only.value ?? '').trim() : ''
  const payload = filter ? { only: filter } : undefined
  if (!(await confirmStart('move_transcoded', kind, payload))) return
  busy.value = true
  error.value = null
  message.value = null
  try {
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
  void refreshSingleGroups()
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
        label="Merge: nur diese Gruppe(n) — kommagetrennt (optional)"
        hint="Empfehlung: erst eine Gruppe testen, dann den Rest. Collapse verarbeitet immer alle Gruppen."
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

      <v-divider class="my-6" />
      <div class="text-subtitle-1 text-medium-emphasis mb-2">Einzel-Film-Ordner zusammenfassen</div>
      <p class="text-body-2 text-medium-emphasis mb-3">
        Findet Verzeichnisse mit genau einem Film inklusive seiner Sidecar-Dateien und schlägt
        ein gemeinsames Zielverzeichnis vor. Wähle die Gruppen aus und lege das gemeinsame
        Zielverzeichnis fest (Vorschlag übernehmen oder ein anderes Verzeichnis wählen).
      </p>
      <div class="d-flex flex-wrap ga-2 mb-4">
        <v-btn variant="tonal" :loading="loadingSingle" :disabled="busy" @click="refreshSingleGroups(false)">
          Vorschläge neu laden
        </v-btn>
        <v-btn variant="tonal" color="primary" :loading="loadingSingle" :disabled="busy" @click="refreshSingleGroups(true)">
          Vorschläge durch LLM prüfen
        </v-btn>
        <v-btn color="warning" variant="tonal" :disabled="busy" @click="applySingleMovieDirs">
          Ausgewählte zusammenfassen
        </v-btn>
      </div>
      <div v-if="!singleGroups.length && !loadingSingle" class="text-body-2 text-medium-emphasis mb-4">
        Keine Einzel-Film-Ordner mit Gruppierungsvorschlag gefunden.
      </div>
      <div v-for="group in singleGroups" :key="group.id" class="mb-3">
        <v-sheet border class="pa-3">
          <div class="d-flex align-center flex-wrap ga-2 mb-2">
            <v-checkbox
              v-model="selectedGroups[group.id]"
              :label="`${group.root}: ${group.proposed_target}`"
              density="compact"
              hide-details
            />
            <v-chip size="small" variant="tonal">{{ group.directories.length }} Ordner</v-chip>
            <v-chip v-if="!group.target_exists" size="small" color="info" variant="tonal">
              neuer Name (Vorschlag)
            </v-chip>
          </div>
          <div class="text-body-2 mb-2">
            Vorschlag: <strong>{{ group.proposed_target }}</strong>
            <span v-if="group.llm_reason" class="text-medium-emphasis">
              &nbsp;— LLM: {{ group.llm_reason }}
            </span>
          </div>
          <v-combobox
            v-model="selectedTargets[group.id]"
            :items="group.target_options"
            label="Gemeinsames Zielverzeichnis (Vorschlag oder Auswahl)"
            density="compact"
            variant="outlined"
            hide-details
            class="mb-2"
          />
          <ul class="text-body-2 mb-0">
            <li v-for="dir in group.directories" :key="dir.name">
              {{ dir.name }} — Film: {{ (dir.movies && dir.movies.length > 1) ? dir.movies.join(', ') : dir.movie }}
              ({{ dir.siblings }} Siblings)
            </li>
          </ul>
        </v-sheet>
      </div>

      <div class="text-subtitle-2 text-medium-emphasis mb-2">Letzter Einzel-Film-Lauf</div>
      <div class="text-body-2 mb-2">
        <span v-if="singleMovieReport && singleMovieReport.summary">{{ singleMovieReport.summary.trim() }}</span>
        <span v-else class="text-medium-emphasis">Noch kein Einzel-Film-Bericht.</span>
      </div>
      <v-sheet border>
        <pre class="mt-report">{{ singleMovieReport?.report || 'Noch keine Ausgabe.' }}</pre>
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
