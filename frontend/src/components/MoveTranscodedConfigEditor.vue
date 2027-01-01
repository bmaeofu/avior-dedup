<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import HelpButton from './HelpButton.vue'
import LinesField from './LinesField.vue'

/** The settings as a form; edits a copy that the page compares and saves. */
const form = defineModel<Record<string, any>>({ required: true })
const props = defineProps<{ disabled?: boolean }>()
const emit = defineEmits<{ invalid: [reason: string] }>()

const { t } = useI18n()
const label = (key: string) => t(`transcoded.settings.key.${key}`)
/** Title of a panel: readable name together with the key to look for in the file. */
const name = (key: string) => `${label(key)} (${key})`
/** Below a field, where a long key also fits on a phone. */
const hint = (key: string, text = '') => [key, missingHint(key) ?? text].filter(Boolean).join(' · ')
const help = (key: string) => t(`transcoded.settings.help.${key}`)

const genreKeys = computed(() => Object.keys(form.value.genres ?? {}))
const sourceKeys = computed(() => Object.keys(form.value.source_dirs ?? {}))
// organize_dirs holds directory names under media_root/tv, NOT genre keys
const genreDirs = computed(() => [...new Set(Object.values(form.value.genres ?? {})
  .map((path) => String(path).replace(/\\/g, '/').split('/')[0]))])
const applyPath = computed(() =>
  String(form.value.plan_file || 'moveplan.txt').replace(/[^\\/]*$/, 'to_be_moved.txt'))

const KEYWORDS = ['krimi_series_keywords', 'dok_series_keywords', 'musik_series_keywords', 'musik_composers']
const RULES = ['epg_genre_rules', 'filename_keyword_rules', 'title_genre_rules', 'description_genre_rules']
/** The program has defaults for keys the file does not mention. */
const missingHint = (key: string) => (key in form.value ? undefined : t('transcoded.settings.missing'))
const list = (value: unknown): string[] => (Array.isArray(value) ? value.map(String) : [])

function setRule(rules: string, genre: string, lines: string[]) {
  form.value[rules] = { ...form.value[rules], [genre]: lines }
}

// `Name: genre` or, just as valid, a plain list of names
const wasList = computed(() => Array.isArray(form.value.known_series))
const knownSeries = computed(() => {
  const value = form.value.known_series
  if (Array.isArray(value)) return value.map(String)
  return Object.entries(value ?? {}).map(([series, genre]) => (genre ? `${series} = ${genre}` : series))
})
function setKnownSeries(lines: string[]) {
  if (wasList.value && !lines.some((line) => line.includes('='))) {
    form.value.known_series = lines
    return
  }
  form.value.known_series = Object.fromEntries(lines.map((line) => {
    const at = line.lastIndexOf('=')
    return at < 0 ? [line, ''] : [line.slice(0, at).trim(), line.slice(at + 1).trim()]
  }).filter(([series]) => series))
}

// kept as text: an emptied field has no number
const occurrences = ref('')
watch(() => form.value.pool_min_occurrences, (value) => {
  if (value === undefined) occurrences.value = ''
  // null stands for an entry that is no number; its text stays
  else if (value !== null && Number(occurrences.value || NaN) !== value) occurrences.value = String(value)
}, { immediate: true })
const occurrencesError = computed(() =>
  ('pool_min_occurrences' in form.value && !/^\d+$/.test(occurrences.value.trim()) ? t('form.countRequired') : ''))
function setOccurrences(value: string) {
  occurrences.value = String(value ?? '')
  // an unusable entry still counts as a change
  form.value.pool_min_occurrences = /^\d+$/.test(occurrences.value.trim()) ? Number(occurrences.value) : null
}
watch(occurrencesError, (reason) => emit('invalid', reason), { immediate: true })
</script>

<template>
  <v-expansion-panels multiple variant="accordion" :disabled="props.disabled">
    <v-expansion-panel :title="t('transcoded.settings.paths')">
      <v-expansion-panel-text>
        <v-text-field
          v-model="form.media_root"
          :label="label('media_root')"
          :hint="hint('media_root', t('transcoded.settings.mediaRootHint'))"
          persistent-hint
          class="mb-4"
        >
          <template #append>
            <HelpButton :title="label('media_root')" :help="help('media_root')" />
          </template>
        </v-text-field>
        <v-row dense>
          <v-col v-for="key in ['log_file', 'plan_file', 'undo_file']" :key="key" cols="12" md="4">
            <v-text-field v-model="form[key]" :label="label(key)" :hint="hint(key)" persistent-hint class="mb-4">
              <template #append>
                <HelpButton :title="label(key)" :help="help(key)" />
              </template>
            </v-text-field>
          </v-col>
        </v-row>
        <p class="text-body-2 text-medium-emphasis">
          {{ t('transcoded.settings.applyPath') }} <code>{{ applyPath }}</code>
        </p>
      </v-expansion-panel-text>
    </v-expansion-panel>

    <v-expansion-panel :title="name('source_dirs')">
      <v-expansion-panel-text>
        <v-text-field
          v-for="key in sourceKeys"
          :key="key"
          v-model="form.source_dirs[key]"
          :label="t('transcoded.settings.sourcePath', { name: key })"
        >
          <template #append>
            <HelpButton :title="t('transcoded.settings.sourcePath', { name: key })" :help="help('source_dirs')" />
          </template>
        </v-text-field>
        <v-select v-model="form.active_sources" :items="sourceKeys" :label="label('active_sources')" :hint="hint('active_sources')" persistent-hint multiple chips class="mb-4">
          <template #append>
            <HelpButton :title="label('active_sources')" :help="help('active_sources')" />
          </template>
        </v-select>
      </v-expansion-panel-text>
    </v-expansion-panel>

    <v-expansion-panel :title="name('genres')">
      <v-expansion-panel-text>
        <v-text-field
          v-for="key in genreKeys"
          :key="key"
          v-model="form.genres[key]"
          :label="t('transcoded.settings.genrePath', { name: key })"
        >
          <template #append>
            <HelpButton :title="t('transcoded.settings.genrePath', { name: key })" :help="help('genres')" />
          </template>
        </v-text-field>
        <v-select
          v-model="form.organize_dirs"
          :items="genreDirs"
          :label="label('organize_dirs')"
          :hint="hint('organize_dirs', t('transcoded.settings.organizeHint'))"
          persistent-hint
          multiple
          chips
          class="mb-4"
        >
          <template #append>
            <HelpButton :title="label('organize_dirs')" :help="help('organize_dirs')" />
          </template>
        </v-select>
        <v-select v-model="form.flat_series_genres" :items="genreKeys" :label="label('flat_series_genres')" :hint="hint('flat_series_genres')" persistent-hint multiple chips class="mb-4">
          <template #append>
            <HelpButton :title="label('flat_series_genres')" :help="help('flat_series_genres')" />
          </template>
        </v-select>
        <v-select v-model="form.excluded_genres" :items="genreKeys" :label="label('excluded_genres')" :hint="hint('excluded_genres')" persistent-hint multiple chips class="mb-4">
          <template #append>
            <HelpButton :title="label('excluded_genres')" :help="help('excluded_genres')" />
          </template>
        </v-select>
        <v-text-field
          :model-value="occurrences"
          :label="label('pool_min_occurrences')"
          :hint="hint('pool_min_occurrences', t('transcoded.settings.occurrencesHint'))"
          :error-messages="occurrencesError || undefined"
          type="number"
          min="0"
          persistent-hint
          @update:model-value="setOccurrences"
        >
          <template #append>
            <HelpButton :title="label('pool_min_occurrences')" :help="help('pool_min_occurrences')" />
          </template>
        </v-text-field>
      </v-expansion-panel-text>
    </v-expansion-panel>

    <v-expansion-panel :title="name('known_series')">
      <v-expansion-panel-text>
        <LinesField
          :model-value="knownSeries"
          :label="label('known_series')"
          :hint="hint('known_series', t('transcoded.settings.knownHint'))"
          :rows="8"
          :help="help('known_series')"
          @update:model-value="setKnownSeries"
        />
      </v-expansion-panel-text>
    </v-expansion-panel>

    <v-expansion-panel :title="name('series_genre_overrides')">
      <v-expansion-panel-text>
        <p class="text-body-2 text-medium-emphasis">{{ t('transcoded.settings.overridesHint') }}</p>
        <v-select
          v-for="(_, series) in form.series_genre_overrides"
          :key="series"
          v-model="form.series_genre_overrides[series]"
          :items="genreKeys"
          :label="String(series)"
        >
          <template #append>
            <HelpButton :title="String(series)" :help="help('series_genre_overrides')" />
          </template>
        </v-select>
      </v-expansion-panel-text>
    </v-expansion-panel>

    <v-expansion-panel :title="t('transcoded.settings.keywords')">
      <v-expansion-panel-text>
        <LinesField
          v-for="key in KEYWORDS"
          :key="key"
          :model-value="list(form[key])"
          :label="label(key)"
          :hint="hint(key, t('transcoded.settings.perLine'))"
          :help="help(key)"
          @update:model-value="form[key] = $event"
        />
      </v-expansion-panel-text>
    </v-expansion-panel>

    <v-expansion-panel v-for="rules in RULES" :key="rules" :title="name(rules)">
      <v-expansion-panel-text>
        <p class="text-body-2 text-medium-emphasis">
          {{ missingHint(rules) ?? t('transcoded.settings.rulesHint') }}
        </p>
        <LinesField
          v-for="genre in genreKeys"
          :key="genre"
          :model-value="list(form[rules]?.[genre])"
          :label="genre"
          :rows="3"
          :help="help(rules)"
          @update:model-value="setRule(rules, genre, $event)"
        />
      </v-expansion-panel-text>
    </v-expansion-panel>
  </v-expansion-panels>
</template>
