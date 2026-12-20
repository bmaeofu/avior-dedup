<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { stringify } from 'yaml'

const props = defineProps<{ data: Record<string, unknown> }>()
const emit = defineEmits<{
  (e: 'save', yaml: string): void
  (e: 'cancel'): void
  (e: 'dirty', isDirty: boolean): void
}>()

// Working copy so Cancel discards changes without mutating the source.
const form = ref<Record<string, any>>(JSON.parse(JSON.stringify(props.data)))

// The parent replaces props.data wholesale after a reload — resync the
// working copy so stale edits never ride along.
watch(() => props.data, (next) => {
  form.value = JSON.parse(JSON.stringify(next))
})

// Any local edit marks the form dirty so the parent can warn before a mode
// switch (or reload) silently discards it. The serialized comparison is
// order-stable because both sides go through the same stringify.
const baseline = computed(() => stringify(props.data))
const isDirty = computed(() => stringify(form.value) !== baseline.value)
watch(isDirty, (value) => emit('dirty', value), { immediate: true })

function lineList(value: unknown): string {
  return Array.isArray(value) ? (value as string[]).join('\n') : ''
}

function setLineList(key: string, raw: string) {
  form.value[key] = raw.split('\n').map((s) => s.trim()).filter(Boolean)
}

const genreKeys = computed<string[]>(() => Object.keys(form.value.genres || {}))
const sourceKeys = computed<string[]>(() => Object.keys(form.value.source_dirs || {}))
// organize_dirs holds directory names under media_root/tv, NOT genre keys
const genreDirs = computed<string[]>(() => Array.from(new Set(
  Object.values(form.value.genres || {}).map((path) =>
    String(path).replace(/\\/g, '/').split('/')[0])
)))
const applyPath = computed<string>(() => {
  const plan: string = form.value.plan_file || 'moveplan.txt'
  const i = plan.lastIndexOf('/')
  return i >= 0 ? `${plan.slice(0, i + 1)}to_be_moved.txt` : 'to_be_moved.txt'
})

function knownSeriesText(): string {
  const value = form.value.known_series
  // A plain name list ('known_series: [Tatort, ...]') is valid config too.
  if (Array.isArray(value)) return (value as string[]).join('\n')
  if (!value || typeof value !== 'object') return ''
  return Object.entries(value as Record<string, string>)
    .map(([name, genre]) => (genre ? `${name} = ${genre}` : name))
    .join('\n')
}

function setKnownSeries(raw: string) {
  const entries: Record<string, string> = {}
  for (const line of raw.split('\n')) {
    const [name, genre] = line.split('=')
    const key = (name ?? '').trim()
    if (!key) continue
    entries[key] = (genre ?? '').trim()
  }
  form.value.known_series = entries
}

function save() {
  emit('save', stringify(form.value))
}

function cancel() {
  // discard the working copy and fall back to the loaded configuration
  form.value = JSON.parse(JSON.stringify(props.data))
  emit('cancel')
}
</script>

<template>
  <div>
    <v-expansion-panels multiple variant="accordion">
      <v-expansion-panel title="Pfade">
        <v-expansion-panel-text>
          <v-text-field v-model="form.media_root" label="media_root (Media-Basis, enthält /tv)" density="compact" />
          <v-row dense>
            <v-col><v-text-field v-model="form.log_file" label="log_file" density="compact" /></v-col>
            <v-col><v-text-field v-model="form.plan_file" label="plan_file" density="compact" /></v-col>
            <v-col><v-text-field v-model="form.undo_file" label="undo_file" density="compact" /></v-col>
          </v-row>
          <v-alert type="info" variant="tonal" density="compact" class="mt-2">
            Apply-Arbeitskopie (abgeleitet von plan_file, nicht editierbar): <code>{{ applyPath }}</code>
          </v-alert>
        </v-expansion-panel-text>
      </v-expansion-panel>

      <v-expansion-panel title="Quellen (source_dirs / active_sources)">
        <v-expansion-panel-text>
          <v-row v-for="(_, key) in form.source_dirs" :key="key" dense class="align-center">
            <v-col cols="3"><v-text-field :model-value="key" :label="`Key ${key}`" readonly density="compact" /></v-col>
            <v-col><v-text-field v-model="form.source_dirs[key]" :label="`Pfad für ${key}`" density="compact" /></v-col>
          </v-row>
          <v-select
            v-model="form.active_sources"
            :items="sourceKeys"
            label="active_sources (aktive Quellen)"
            multiple
            chips
            density="compact"
          />
        </v-expansion-panel-text>
      </v-expansion-panel>

      <v-expansion-panel title="Genres &amp; Zielordner">
        <v-expansion-panel-text>
          <v-row v-for="(_, g) in form.genres" :key="g" dense class="align-center">
            <v-col cols="3"><v-text-field :model-value="g" label="Genre" readonly density="compact" /></v-col>
            <v-col><v-text-field v-model="form.genres[g]" :label="`Zielordner für ${g}`" density="compact" /></v-col>
          </v-row>
          <v-select
            v-model="form.organize_dirs"
            :items="genreDirs"
            label="organize_dirs (Organize-Roots)"
            hint="Verzeichnisnamen unter media_root/tv, keine Genre-Keys"
            persistent-hint
            multiple
            chips
            density="compact"
            class="mt-2"
          />
          <v-select
            v-model="form.flat_series_genres"
            :items="genreKeys"
            label="flat_series_genres (flach, kein Serien-Unterordner)"
            multiple
            chips
            density="compact"
          />
          <v-select
            v-model="form.excluded_genres"
            :items="genreKeys"
            label="excluded_genres (nie verschieben)"
            multiple
            chips
            density="compact"
          />
          <v-text-field
            v-model.number="form.pool_min_occurrences"
            label="pool_min_occurrences (min. Pool-Vorkommen)"
            type="number"
            density="compact"
          />
        </v-expansion-panel-text>
      </v-expansion-panel>

      <v-expansion-panel title="Bekannte Serien (known_series)">
        <v-expansion-panel-text>
          <p class="text-caption mb-2">
            Serien ohne vorhandenen Ordner und ohne Episoden-Marker: eine Zeile
            <code>Name = genre</code> erzeugt <code>Zielordner/Name</code>; ohne
            Genre entscheiden Override/EPG/Keywords/Pool. Eine reine Namensliste
            (ohne <code>= genre</code>) ist ebenfalls gültig.
          </p>
          <v-textarea
            :model-value="knownSeriesText()"
            label="known_series (Name = genre, eine pro Zeile)"
            rows="8"
            density="compact"
            @update:model-value="setKnownSeries"
          />
        </v-expansion-panel-text>
      </v-expansion-panel>

      <v-expansion-panel title="Serien-Genre-Overrides (serienname → genre)">
        <v-expansion-panel-text>
          <p class="text-caption mb-2">
            Gezielte Zuordnung einzelner Serien zu einem Genre (krimi|serien|dok|musik|filme|unterhaltung).
          </p>
          <v-row v-for="(_, name, idx) in form.series_genre_overrides" :key="idx" dense class="align-center">
            <v-col><v-text-field :model-value="name" label="Serienname" readonly density="compact" /></v-col>
            <v-col cols="4">
              <v-select v-model="form.series_genre_overrides[name]" :items="genreKeys" label="Genre" density="compact" />
            </v-col>
          </v-row>
        </v-expansion-panel-text>
      </v-expansion-panel>

      <v-expansion-panel title="Serien-Keywords (Krimi / Doku / Musik / Komponisten)">
        <v-expansion-panel-text>
          <v-textarea
            :model-value="lineList(form.krimi_series_keywords)"
            label="krimi_series_keywords (ein Keyword pro Zeile)"
            rows="5"
            density="compact"
            @update:model-value="(v: string) => setLineList('krimi_series_keywords', v)"
          />
          <v-textarea
            :model-value="lineList(form.dok_series_keywords)"
            label="dok_series_keywords"
            rows="6"
            density="compact"
            @update:model-value="(v: string) => setLineList('dok_series_keywords', v)"
          />
          <v-textarea
            :model-value="lineList(form.musik_series_keywords)"
            label="musik_series_keywords"
            rows="4"
            density="compact"
            @update:model-value="(v: string) => setLineList('musik_series_keywords', v)"
          />
          <v-textarea
            :model-value="lineList(form.musik_composers)"
            label="musik_composers"
            rows="4"
            density="compact"
            @update:model-value="(v: string) => setLineList('musik_composers', v)"
          />
        </v-expansion-panel-text>
      </v-expansion-panel>

      <v-expansion-panel
        v-for="rules in ['epg_genre_rules', 'filename_keyword_rules', 'title_genre_rules', 'description_genre_rules']"
        :key="rules"
        :title="`${rules} (Genre → Keywords)`"
      >
        <v-expansion-panel-text>
          <v-textarea
            v-for="g in genreKeys"
            :key="rules + g"
            :model-value="lineList(form[rules]?.[g])"
            :label="g"
            rows="3"
            density="compact"
            @update:model-value="
              (v: string) => {
                form[rules][g] = v.split('\n').map((s) => s.trim()).filter(Boolean)
              }
            "
          />
        </v-expansion-panel-text>
      </v-expansion-panel>
    </v-expansion-panels>

    <div class="mt-4 d-flex align-center flex-wrap ga-3">
      <v-btn color="primary" variant="tonal" @click="save">Speichern</v-btn>
      <v-btn variant="tonal" :disabled="!isDirty" @click="cancel">Verwerfen</v-btn>
      <span class="text-caption text-medium-emphasis">
        Beim Speichern wird der Inhalt als gültiges YAML serialisiert — Formatfehler sind ausgeschlossen.
      </span>
    </div>
  </div>
</template>
