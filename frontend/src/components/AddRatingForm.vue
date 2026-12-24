<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import type { AddRatingRequest, SourceDir } from '../types'
import { useAddRating } from '../composables/useAddRating'
import DirectoryPicker from './DirectoryPicker.vue'

const props = defineProps<{ submitting?: boolean }>()
const emit = defineEmits<{ start: [AddRatingRequest] }>()

const { loadSourceDirs, saveSourceDir, deleteSourceDir } = useAddRating()
const pickerOpen = ref(false)

const BOOLEAN_FLAGS = [
  ['--all-nfo-ok', 'Alle NFOs als OK markieren'],
  ['--nfostatus-reset', 'NFO-Status zurücksetzen'],
  ['--print-score', 'Score ausgeben'],
  ['--print-recognized-meta-data', 'Erkannte Metadaten ausgeben'],
  ['--print-change-reason', 'NFO-Änderungsgrund ausgeben'],
  ['--use-plot-similarity', 'Plotvergleich per LLM bei niedrigem Score (kann NFO-Score erhöhen)'],
  ['--write-plot-comparison-data', 'Plot-Vergleichsdaten schreiben'],
  ['--enable-rescraping', 'NFO bei Problemen automatisch aktualisieren/neu suchen'],
  ['--update-nfo', 'NFO-Dateien aktualisieren'],
  ['--recursive', 'Unterverzeichnisse durchsuchen'],
  ['--remove-ratings', 'Bewertungen entfernen'],
  ['--remove-orphan-md', 'Verwaiste Metadaten entfernen'],
  ['--yearless-fallback', 'Suche ohne Jahresangabe erlauben'],
  ['--multilevel-query', 'Alte Mehrjahres-Suche verwenden'],
] as const

const NUMBER_FLAGS = [
  ['--max-days', 'Maximales Alter (Tage)'],
  ['--max-days-plot', 'Maximales Plot-Alter (Tage)'],
  ['--low-score-threshold', 'Schwellwert für niedrige Bewertung'],
  ['--year-diff-threshold', 'Maximale Jahresabweichung'],
  ['--plot-min-words', 'Minimale Plot-Wortzahl'],
  ['--plot-llm-threshold', 'Plot-Schwelle (LLM-Fallback)'],
  ['--llm-candidate-min-score', 'Mindestbewertung für LLM-Kandidaten'],
] as const

const sourceDir = ref('')
const outputFile = ref('rating_output.txt')
const extraFlags = ref('')
const dirs = ref<SourceDir[]>([])
const error = ref<string | null>(null)
const message = ref<string | null>(null)
const saving = ref(false)
const deleting = ref(false)

const booleanFlags = ref<Record<string, boolean>>({
  '--use-plot-similarity': true,
  '--write-plot-comparison-data': true,
  '--print-score': true,
})

const numberFlags = ref<Record<string, string>>({
  '--max-days': '0',
  '--max-days-plot': '60',
  '--low-score-threshold': '12',
  '--year-diff-threshold': '2',
  '--plot-min-words': '10',
  '--plot-llm-threshold': '0.8',
  '--llm-candidate-min-score': '3',
})

const dirPaths = computed(() => dirs.value.map((dir) => dir.path))
const isMultilevelBlocked = computed(() => !booleanFlags.value['--enable-rescraping'])

watch(
  () => booleanFlags.value['--enable-rescraping'],
  (enabled) => {
    if (!enabled) booleanFlags.value['--multilevel-query'] = false
  },
)

onMounted(async () => {
  try {
    dirs.value = await loadSourceDirs()
    if (dirs.value.length > 0 && !sourceDir.value) sourceDir.value = dirs.value[0].path
  } catch (e) {
    // Suggestions are optional; the field still accepts a path.
  }
})

async function refreshDirs() {
  dirs.value = await loadSourceDirs()
}

async function savePath() {
  const path = sourceDir.value.trim()
  if (!path) return
  saving.value = true
  error.value = null
  message.value = null
  try {
    await saveSourceDir(path)
    await refreshDirs()
  } catch (e) {
    // keep the list in sync, but surface WHY the save failed
    await refreshDirs()
    const text = e instanceof Error ? e.message : ''
    if (/already saved/i.test(text)) {
      message.value = 'Pfad ist bereits gespeichert.'
    } else {
      error.value = text || 'Pfad konnte nicht gespeichert werden.'
    }
  } finally {
    saving.value = false
  }
}

async function removePath() {
  const stored = dirs.value.find((dir) => dir.path === sourceDir.value.trim())
  if (!stored) return
  deleting.value = true
  error.value = null
  try {
    await deleteSourceDir(stored.id)
    await refreshDirs()
    sourceDir.value = dirs.value.length > 0 ? dirs.value[0].path : ''
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Quellverzeichnis konnte nicht entfernt werden.'
  } finally {
    deleting.value = false
  }
}

function submit() {
  if (props.submitting) return
  const source = sourceDir.value.trim()
  if (!source) {
    error.value = 'Bitte ein Quellverzeichnis angeben.'
    return
  }

  const flags: string[] = BOOLEAN_FLAGS.flatMap(([flag]) =>
    booleanFlags.value[flag] ? [flag] : [],
  )
  for (const [flag] of NUMBER_FLAGS) {
    const value = numberFlags.value[flag]?.trim()
    if (value) flags.push(flag, value)
  }
  flags.push(...extraFlags.value.trim().split(/\s+/).filter(Boolean))

  // the parent holds the submitting state for the whole async start; the
  // button stays busy until its promise resolves (navigate or error)
  error.value = null
  emit('start', { source_dir: source, output_file: outputFile.value.trim() || 'rating_output.txt', flags })
}
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Neuen Add-Rating-Lauf starten</v-card-title>
      <v-card-subtitle>Wähle ein Quellverzeichnis und die Optionen für die Bewertung.</v-card-subtitle>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-4">{{ error }}</v-alert>
      <v-alert v-if="message" type="info" variant="tonal" class="mb-4">{{ message }}</v-alert>

      <div class="text-subtitle-2 text-medium-emphasis mb-2">Quelle</div>
      <v-row dense>
        <v-col cols="12" md="8" class="d-flex align-center ga-2">
          <v-combobox
            v-model="sourceDir"
            :items="dirPaths"
            label="Quellverzeichnis"
            placeholder="/media/filme"
            density="compact"
            hide-details
            class="flex-grow-1"
          />
          <v-btn
            icon="mdi-folder-open"
            size="small"
            variant="tonal"
            aria-label="Verzeichnis aus /media auswählen"
            @click="pickerOpen = true"
          />
        </v-col>
        <v-col cols="12" md="4" class="d-flex align-center">
          <v-btn
            size="small"
            variant="tonal"
            class="mr-2"
            :loading="saving"
            :disabled="!sourceDir.trim()"
            @click="savePath"
          >
            Pfad speichern
          </v-btn>
          <v-btn
            size="small"
            variant="tonal"
            color="error"
            :loading="deleting"
            :disabled="!dirs.some((dir) => dir.path === sourceDir.trim())"
            @click="removePath"
          >
            Entfernen
          </v-btn>
        </v-col>
      </v-row>

      <div class="text-subtitle-2 text-medium-emphasis mt-4 mb-2">Optionen</div>
      <v-row dense>
        <v-col
          v-for="[flag, label] in BOOLEAN_FLAGS"
          :key="flag"
          cols="12"
          md="6"
        >
          <v-checkbox
            v-model="booleanFlags[flag]"
            :label="label"
            :disabled="flag === '--multilevel-query' && isMultilevelBlocked"
            density="compact"
            hide-details
            persistent-hint
            :hint="flag === '--multilevel-query' && isMultilevelBlocked ? 'Nur mit --enable-rescraping wirksam.' : undefined"
          />
        </v-col>
      </v-row>

      <div class="text-subtitle-2 text-medium-emphasis mt-4 mb-2">Zahlenwerte</div>
      <v-row dense>
        <v-col
          v-for="[flag, label] in NUMBER_FLAGS"
          :key="flag"
          cols="12"
          md="4"
        >
          <v-text-field
            v-model="numberFlags[flag]"
            :label="label"
            type="number"
            density="compact"
            hide-details
            persistent-placeholder
            placeholder="Nicht gesetzt"
          />
        </v-col>
      </v-row>

      <div class="text-subtitle-2 text-medium-emphasis mt-4 mb-2">Ausgabe</div>
      <v-row dense>
        <v-col cols="12" md="6">
          <v-text-field
            v-model="outputFile"
            label="Output-Dateiname"
            density="compact"
            hide-details
            hint="Wird im Quellverzeichnis abgelegt."
            persistent-hint
          />
        </v-col>
        <v-col cols="12" md="6">
          <v-text-field
            v-model="extraFlags"
            label="Weitere Flags (durch Leerzeichen getrennt)"
            density="compact"
            hide-details
            placeholder="--dry-run --verbose"
          />
        </v-col>
      </v-row>
    </v-card-text>

    <v-divider />
    <v-card-actions>
      <v-spacer />
      <v-btn color="primary" variant="tonal" :loading="props.submitting" @click="submit">
        Lauf starten
      </v-btn>
    </v-card-actions>
    <DirectoryPicker
      v-model="pickerOpen"
      :initial-path="sourceDir"
      :saved-paths="dirPaths"
      @select="sourceDir = $event"
    />
  </v-card>
</template>
