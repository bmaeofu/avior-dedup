<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import { confirmStart } from '../lib/confirmRules'
import type {
  MoveTranscodedKind, ReclassifyErrorLog, ReclassifyRow,
} from '../types'

type SortKey = 'directory' | 'current' | 'target' | 'genre' | 'reason' | 'evidence'
type SortState = { key: SortKey; desc: boolean }

const sortColumns: { key: SortKey; label: string; value: (row: ReclassifyRow) => string }[] = [
  { key: 'directory', label: 'Verzeichnis / Quelle', value: (row) => row.directory },
  { key: 'current', label: 'Aktuell', value: (row) => row.current_root },
  { key: 'target', label: 'Ziel', value: (row) => row.proposed_target },
  { key: 'genre', label: 'Genre', value: (row) => row.llm_genre },
  { key: 'reason', label: 'Begründung', value: (row) => row.reason },
  { key: 'evidence', label: 'Beleg', value: (row) => row.evidence },
]

const router = useRouter()
const {
  start,
  loadReclassifyReport,
  saveReclassifyApproval,
  loadReclassifyErrorLogs,
  loadReclassifyErrorLog,
  loadReclassifyUndo,
} = useMoveTranscoded()

const generated = ref<string>('')
const counts = ref<Record<string, number>>({})
const stale = ref(false)
const rows = ref<ReclassifyRow[]>([])
const selected = reactive<Record<string, boolean>>({})
const search = ref('')
const currentFilter = ref('')
const targetFilter = ref('')
const sorts = reactive<Record<string, SortState>>({})
const undoFiles = ref<string[]>([])
const errorLogs = ref<ReclassifyErrorLog[]>([])
const openErrorLog = ref<ReclassifyErrorLog | null>(null)
const errorLogContent = ref('')
const busy = ref(false)
const error = ref<string | null>(null)
const message = ref<string | null>(null)
// ids the server currently has stored as approved — a section-scoped save
// must preserve the other sections' approvals
const savedIds = ref<Set<string>>(new Set())

function uniqueValues(values: string[]): string[] {
  return [...new Set(values.filter(Boolean))].sort((a, b) =>
    a.localeCompare(b, 'de', { sensitivity: 'base' }))
}

const currentOptions = computed(() => uniqueValues(rows.value.map((row) => row.current_root)))
const targetOptions = computed(() => uniqueValues(rows.value.map((row) => row.proposed_target)))

const filtered = computed(() => {
  const term = search.value.trim().toLocaleLowerCase()
  const current = currentFilter.value?.trim() ?? ''
  const target = targetFilter.value?.trim() ?? ''
  return rows.value.filter((row) => {
    if (current && row.current_root !== current) return false
    if (target && row.proposed_target !== target) return false
    if (!term) return true
    return [row.directory, row.source_path, row.reason, row.evidence]
      .some((value) => value.toLocaleLowerCase().includes(term))
  })
})
const corrections = computed(() => filtered.value.filter(
  (row) => row.category === 'correction' && row.scope === 'directory'))
const mixed = computed(() => filtered.value.filter(
  (row) => row.category === 'mixed' && row.scope === 'file'))
const review = computed(() => filtered.value.filter((row) => row.category === 'review'))
const selectedCount = computed(() => rows.value.filter((row) => selected[row.id]).length)
function selectedCountFor(items: ReclassifyRow[]): number {
  return items.filter((row) => selected[row.id]).length
}

async function refresh() {
  error.value = null
  try {
    const data = await loadReclassifyReport()
    rows.value = data.report.rows
    generated.value = data.report.generated
    counts.value = data.report.counts
    stale.value = data.stale
    savedIds.value = new Set(data.approval.rows.map((item) => item.id))
    for (const row of rows.value) {
      if (!(row.id in selected)) selected[row.id] = savedIds.value.has(row.id)
    }
    undoFiles.value = await loadReclassifyUndo()
    errorLogs.value = await loadReclassifyErrorLogs()
  } catch (e) {
    error.value = e instanceof Error
      ? `${e.message} — bitte zuerst einen Audit-Lauf starten.`
      : 'Bericht konnte nicht geladen werden.'
  }
}

function compareRows(a: ReclassifyRow, b: ReclassifyRow, key: SortKey): number {
  const column = sortColumns.find((item) => item.key === key)!
  const left = column.value(a).trim()
  const right = column.value(b).trim()
  if (!left || !right) return left === right ? 0 : left ? -1 : 1
  return left.localeCompare(right, 'de', { sensitivity: 'base', numeric: true })
}

function sectionRows(section: string, items: ReclassifyRow[]): ReclassifyRow[] {
  const state = sorts[section] ?? { key: 'directory' as SortKey, desc: false }
  return [...items].sort((a, b) => {
    const result = compareRows(a, b, state.key)
    return state.desc ? -result : result
  })
}

function toggleSort(section: string, key: SortKey): void {
  const state = sorts[section]
  if (state?.key === key) state.desc = !state.desc
  else sorts[section] = { key, desc: false }
}

function sortLabel(section: string, key: SortKey, label: string): string {
  const state = sorts[section]
  return state?.key === key ? `${label} ${state.desc ? '▼' : '▲'}` : label
}

function ariaSort(section: string, key: SortKey): 'none' | 'ascending' | 'descending' {
  const state = sorts[section]
  if (!state || state.key !== key) return 'none'
  return state.desc ? 'descending' : 'ascending'
}

function approveAll(items: ReclassifyRow[]) {
  for (const row of items) selected[row.id] = true
}

function approveVisible(section: string, items: ReclassifyRow[]) {
  for (const row of sectionRows(section, items)) selected[row.id] = true
}

function clearSection(items: ReclassifyRow[]) {
  for (const row of items) selected[row.id] = false
}

function rowsInSection(key: string): ReclassifyRow[] {
  if (key === 'corrections') {
    return rows.value.filter((row) => row.category === 'correction' && row.scope === 'directory')
  }
  if (key === 'mixed') {
    return rows.value.filter((row) => row.category === 'mixed' && row.scope === 'file')
  }
  return rows.value.filter((row) => row.category === 'review')
}

async function persistApproval(ids: string[], label: string) {
  busy.value = true
  error.value = null
  message.value = null
  try {
    await saveReclassifyApproval(ids)
    message.value = `${label}${ids.length} Freigabe(n) gespeichert.`
    await refresh()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Freigaben konnten nicht gespeichert werden.'
  } finally {
    busy.value = false
  }
}

async function save() {
  await persistApproval(
    rows.value.filter((row) => selected[row.id]).map((row) => row.id),
    '',
  )
}

async function saveSection(key: string, title: string) {
  // scoped save: this section's current selection, plus every OTHER row the
  // server already has approved — a section save must not silently clear
  // the other sections' approvals
  const sectionRows = rowsInSection(key)
  const inSection = new Set(sectionRows.map((row) => row.id))
  const ids = [
    ...rows.value
      .filter((row) => !inSection.has(row.id) && savedIds.value.has(row.id))
      .map((row) => row.id),
    ...sectionRows.filter((row) => selected[row.id]).map((row) => row.id),
  ]
  await persistApproval(ids, `${title}: `)
}

async function showErrorLog(entry: ReclassifyErrorLog) {
  busy.value = true
  error.value = null
  try {
    openErrorLog.value = entry
    errorLogContent.value = await loadReclassifyErrorLog(entry.name)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Fehlerprotokoll konnte nicht geladen werden.'
  } finally {
    busy.value = false
  }
}

async function run(
  kind: MoveTranscodedKind,
  label: string,
  payload?: { retry_run?: string | null },
) {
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

onMounted(() => { void refresh() })
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Reclassify Audit</v-card-title>
      <v-card-subtitle>
        Bestehende Genre-Verzeichnisse prüfen, Ergebnisse freigeben und Moves im Container ausführen.
      </v-card-subtitle>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-alert type="info" variant="tonal" class="mb-3">
        Der Audit verschiebt nichts. Erst nach gespeicherter Freigabe führt „Moves ausführen"
        die Verschiebungen im Container über den sicheren Mover mit Undo aus.
      </v-alert>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <v-alert v-if="message" type="success" variant="tonal" class="mb-3">{{ message }}</v-alert>
      <v-alert v-if="stale" type="warning" variant="tonal" class="mb-3">
        Der Bericht ist neuer als die gespeicherten Freigaben — bitte erneut prüfen und freigeben.
      </v-alert>

      <div class="d-flex flex-wrap ga-2 mb-4">
        <v-btn variant="tonal" :disabled="busy" @click="run('reclassify_audit', 'Audit starten')">
          Audit starten
        </v-btn>
        <v-btn variant="tonal" :disabled="busy" @click="refresh">Bericht neu laden</v-btn>
        <v-btn color="primary" variant="tonal" :disabled="busy" @click="save">
          Freigaben speichern ({{ selectedCount }})
        </v-btn>
        <v-btn color="warning" variant="tonal" :disabled="busy || !selectedCount"
               @click="run('reclassify_apply', 'Freigegebene Moves ausführen')">
          Moves ausführen
        </v-btn>
        <v-btn variant="tonal" :disabled="busy" @click="run('reclassify_undo', 'Undo ausführen')">
          Undo
        </v-btn>
      </div>

      <div v-if="generated" class="text-caption text-medium-emphasis mb-3">
        Bericht: {{ generated }} · Korrekturen: {{ counts.corrections || 0 }} ·
        Gemischt: {{ counts.mixed || 0 }} · Prüfung: {{ counts.review || 0 }}
      </div>
      <v-text-field v-model="search" label="Suche in Pfad, Grund und Beleg" density="compact"
                    clearable class="mb-2" />
      <v-row dense class="mb-4">
        <v-col cols="12" md="5">
          <v-select v-model="currentFilter" :items="currentOptions" label="Aktuell"
                    density="compact" clearable hide-details />
        </v-col>
        <v-col cols="12" md="5">
          <v-select v-model="targetFilter" :items="targetOptions" label="Ziel"
                    density="compact" clearable hide-details />
        </v-col>
        <v-col cols="12" md="2" class="d-flex align-center text-caption text-medium-emphasis">
          {{ filtered.length }} / {{ rows.length }} Zeilen
        </v-col>
      </v-row>

      <template v-for="section in [
        { key: 'corrections', title: 'Eindeutige Ordner', items: corrections },
        { key: 'mixed', title: 'Gemischte Verzeichnisse (einzelne Movies)', items: mixed },
        { key: 'review', title: 'Prüfliste', items: review },
      ]" :key="section.key">
        <div class="d-flex flex-wrap align-center ga-2 mb-2">
          <div class="text-subtitle-1">{{ section.title }} ({{ section.items.length }})</div>
          <v-btn size="small" variant="tonal" :disabled="busy"
                 @click="approveAll(section.items)">Alle freigeben</v-btn>
          <v-btn size="small" variant="outlined" :disabled="busy"
                 @click="approveVisible(section.key, section.items)">
            Sichtbare markieren ({{ section.items.length }})
          </v-btn>
          <v-btn size="small" variant="tonal" :disabled="busy"
                 @click="clearSection(section.items)">Auswahl aufheben</v-btn>
          <v-btn size="small" color="primary" variant="text" :disabled="busy"
                 @click="saveSection(section.key, section.title)">
            Freigaben speichern ({{ selectedCountFor(section.items) }})
          </v-btn>
        </div>
        <v-sheet border class="mb-6">
          <v-table density="compact" class="audit-table">
            <thead>
              <tr>
                <th>Freigabe</th>
                <th v-for="column in sortColumns" :key="column.key"
                    :aria-sort="ariaSort(section.key, column.key)">
                  <button
                    type="button"
                    class="sort-button"
                    @click="toggleSort(section.key, column.key)"
                  >
                    {{ sortLabel(section.key, column.key, column.label) }}
                  </button>
                </th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="!section.items.length">
                <td colspan="7" class="text-medium-emphasis">Keine Einträge.</td>
              </tr>
              <tr v-for="row in sectionRows(section.key, section.items)" :key="row.id">
                <td>
                  <v-checkbox v-model="selected[row.id]" density="compact" hide-details />
                </td>
                <td>
                  <div class="path-cell">{{ row.directory }}</div>
                  <div v-if="row.source_path && row.source_path !== row.directory"
                       class="path-cell text-caption text-medium-emphasis">
                    {{ row.source_path }}
                  </div>
                </td>
                <td>{{ row.current_root }}</td>
                <td class="path-cell">{{ row.proposed_target }}</td>
                <td>{{ row.llm_genre }}</td>
                <td>{{ row.reason }}</td>
                <td>{{ row.evidence }}</td>
              </tr>
            </tbody>
          </v-table>
        </v-sheet>
      </template>

      <v-divider class="my-4" />
      <div class="text-subtitle-1 mb-2">Fehlerprotokolle</div>
      <div v-if="!errorLogs.length" class="text-caption text-medium-emphasis">
        Keine Fehlerprotokolle vorhanden.
      </div>
      <v-table v-else density="compact" class="audit-table">
        <thead>
          <tr>
            <th>Lauf</th>
            <th>Datetime</th>
            <th>Wiederholbar</th>
            <th>Aktion</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="entry in errorLogs" :key="entry.name">
            <td>{{ entry.run_id }}</td>
            <td>{{ entry.datetime }}</td>
            <td>{{ entry.retries }}</td>
            <td>
              <v-btn size="small" variant="text" :disabled="busy"
                     @click="showErrorLog(entry)">Anzeigen</v-btn>
              <v-btn v-if="entry.retries" size="small" color="warning" variant="tonal"
                     :disabled="busy"
                     @click="run('reclassify_retry', `Fehler von Lauf ${entry.run_id} erneut ausführen`, { retry_run: entry.run_id })">
                Erneut ausführen
              </v-btn>
            </td>
          </tr>
        </tbody>
      </v-table>
      <pre v-if="openErrorLog" class="error-log">{{ errorLogContent }}</pre>

      <div v-if="undoFiles.length" class="text-caption text-medium-emphasis">
        Undo-Dateien: <span v-for="file in undoFiles" :key="file" class="path-cell">{{ file }} </span>
      </div>
    </v-card-text>
  </v-card>
</template>

<style scoped>
.audit-table td { vertical-align: top; }
.audit-table th .sort-button {
  cursor: pointer;
  user-select: none;
  padding: 0;
  border: none;
  background: none;
  color: inherit;
  font: inherit;
  text-align: inherit;
  width: 100%;
}
.path-cell { word-break: break-all; }
.error-log {
  max-height: 320px;
  overflow: auto;
  padding: 8px;
  background: rgb(var(--v-theme-surface));
  white-space: pre-wrap;
  font-size: 12px;
}
</style>
