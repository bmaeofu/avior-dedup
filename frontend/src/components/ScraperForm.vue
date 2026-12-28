<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { ScraperRequest, SourceDir } from '../types'
import { useScraper } from '../composables/useScraper'
import DirectoryPicker from './DirectoryPicker.vue'

const props = defineProps<{ submitting?: boolean }>()
const emit = defineEmits<{ start: [ScraperRequest] }>()

const { loadSourceDirs, saveSourceDir, deleteSourceDir, loadIgnoredDirs } = useScraper()
const { t } = useI18n()
const pickerOpen = ref(false)

const BOOLEAN_FLAGS = [
  ['--recursive', 'Unterverzeichnisse durchsuchen'],
  ['--skip-series', 'Episoden überspringen (S01E02, (7), 2x07 …)'],
  ['--scan-all', 'Alle Dateien scannen (auch ohne Movie-Erkennung)'],
  ['--use-plot-similarity', 'Plotvergleich per LLM bei niedrigem Score'],
  ['--yearless-fallback', 'Suche ohne Jahresangabe erlauben'],
  ['--delete-scrapefail-marker', '.scrapefail-Marker vor dem Lauf löschen'],
  ['--report-artwork', 'Artwork nur prüfen und berichten'],
  ['--mark-artwork-problems', 'Artwork-Probleme in nfostatus markieren'],
  ['--update-missing-artwork', 'Fehlendes/defektes Artwork ergänzen'],
  ['--use-runtime-to-validate', 'Laufzeit zur Validierung nutzen'],
] as const

const NUMBER_FLAGS = [
  ['--exclude-failed', 'Fehlgeschlagene Dateien erneut versuchen nach (Tage)'],
  ['--runtime-upper-pct', 'Obergrenze Laufzeit (%)'],
  ['--runtime-lower-pct-short', 'Aufnahme ≤ 15 min: Kandidat darf bis zu {value} % kürzer sein'],
  ['--runtime-lower-pct-mid', 'Aufnahme > 15 bis 60 min: Kandidat darf bis zu {value} % kürzer sein'],
  ['--runtime-lower-pct-long', 'Aufnahme > 60 min: Kandidat darf bis zu {value} % kürzer sein'],
  ['--low-score-threshold', 'Schwellwert für niedrige Bewertung'],
  ['--plot-llm-threshold', 'Plot-Schwelle (LLM-Fallback)'],
] as const

const sourceDir = ref('')
const outputFile = ref('scraper_output.txt')
const extraFlags = ref('')
const dirs = ref<SourceDir[]>([])
const ignoredDirs = ref<string[]>([])
const selectedIgnored = ref<string[]>([])
const error = ref<string | null>(null)
const message = ref<string | null>(null)
const saving = ref(false)
const deleting = ref(false)

const booleanFlags = ref<Record<string, boolean>>({
  '--skip-series': true,
  '--use-plot-similarity': true,
})

const numberFlags = ref<Record<string, string>>({
  '--exclude-failed': '60',
  '--runtime-upper-pct': '10',
  '--runtime-lower-pct-short': '30',
  '--runtime-lower-pct-mid': '20',
  '--runtime-lower-pct-long': '15',
  '--low-score-threshold': '12',
  '--plot-llm-threshold': '0.8',
})

function numberLabel(flag: string, label: string): string {
  return label.replace('{value}', numberFlags.value[flag]?.trim() || '–')
}

const dirPaths = computed(() => dirs.value.map((dir) => dir.path))
const canSave = computed(
  () => sourceDir.value.trim() !== '' && !dirs.value.some((dir) => dir.path === sourceDir.value.trim()),
)
const canRemove = computed(() => dirs.value.some((dir) => dir.path === sourceDir.value.trim()))

onMounted(async () => {
  try {
    dirs.value = await loadSourceDirs()
    if (dirs.value.length > 0 && !sourceDir.value.trim()) sourceDir.value = dirs.value[0].path
  } catch {
    // Suggestions are optional; the field still accepts a path.
  }
  try {
    ignoredDirs.value = await loadIgnoredDirs()
    selectedIgnored.value = [...ignoredDirs.value]
  } catch {
    // Ignored dirs are optional.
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
    if (value) flags.push(`${flag}=${value}`)
  }
  if (selectedIgnored.value.length) {
    flags.push(`--ignored-dirs=${selectedIgnored.value.join(',')}`)
  }
  flags.push(...extraFlags.value.trim().split(/\s+/).filter(Boolean))

  // the parent holds the submitting state for the whole async start; the
  // button stays busy until its promise resolves (navigate or error)
  error.value = null
  emit('start', { source_dir: source, output_file: outputFile.value.trim() || 'scraper_output.txt', flags })
}
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Neuen Scraper-Lauf starten</v-card-title>
      <v-card-subtitle>Fehlende NFO-Dateien für .mkv/.mp4 erzeugen.</v-card-subtitle>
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
            placeholder="/media"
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
            :disabled="!canSave"
            @click="savePath"
          >
            Pfad speichern
          </v-btn>
          <v-btn
            size="small"
            variant="tonal"
            color="error"
            :loading="deleting"
            :disabled="!canRemove"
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
            density="compact"
            hide-details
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
            :label="numberLabel(flag, label)"
            type="number"
            density="compact"
            hide-details
          />
        </v-col>
      </v-row>

      <div class="text-subtitle-2 text-medium-emphasis mt-4 mb-2">Ignorierte Verzeichnisse</div>
      <v-select
        v-model="selectedIgnored"
        :items="ignoredDirs"
        label="Für diesen Lauf ignorieren"
        multiple
        chips
        density="compact"
        hide-details="auto"
        :disabled="ignoredDirs.length === 0"
        :hint="ignoredDirs.length === 0 ? `Liste unter „${t('nav.ignoredDirs')}“ pflegen.` : undefined"
        persistent-hint
      />

      <div class="text-subtitle-2 text-medium-emphasis mt-4 mb-2">Ausgabe</div>
      <v-row dense>
        <v-col cols="12" md="6">
          <v-text-field
            v-model="outputFile"
            label="Output-Dateiname"
            density="compact"
            hide-details="auto"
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
            placeholder="--multilevel-query"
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
