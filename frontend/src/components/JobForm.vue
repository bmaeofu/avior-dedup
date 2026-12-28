<script setup lang="ts">
import { reactive, computed, ref, onMounted, watch } from 'vue'
import type { JobRequest, SelectionPriority } from '../types'
import DirectoryPicker from './DirectoryPicker.vue'
// ListEditor not used anymore for semantic prefixes (selection-only)

const emit = defineEmits<{
  start: [request: JobRequest]
}>()

const sourceSuggestions = ref<string[]>([])
const pickerOpen = ref(false)
const targetSuggestions = ref<string[]>([])
const ignoredDirSuggestions = ref<string[]>([])
const semanticPrefixSuggestions = ref<string[]>([])

onMounted(async () => {
  try {
    const [pathsRes, ignoredRes, semRes] = await Promise.allSettled([
      fetch('/api/config/path_suggestions'),
      fetch('/api/config/ignored_dirs'),
      fetch('/api/config/semantic_prefixes'),
    ])

    const ignoredFromConfig =
      ignoredRes.status === 'fulfilled' && ignoredRes.value.ok
        ? await ignoredRes.value.json()
        : []

    if (pathsRes.status === 'fulfilled' && pathsRes.value.ok) {
      const data = await pathsRes.value.json()
      sourceSuggestions.value = data.source_paths ?? []
      targetSuggestions.value = data.target_paths ?? []
    }

    // Show only entries from ignored_dirs.yaml for the ignored-directories chooser
    ignoredDirSuggestions.value = Array.isArray(ignoredFromConfig) ? ignoredFromConfig : []
    // Pre-select all configured entries: most are needed and non-existent
    // directories are harmless. The user can deselect the unneeded ones.
    form.ignored_directories = [...ignoredDirSuggestions.value]
    // Semantic prefix suggestions (admin-configurable)
    semanticPrefixSuggestions.value =
      semRes.status === 'fulfilled' && semRes.value.ok ? await semRes.value.json() : []
  } catch {
    // suggestions are optional, ignore errors
  }
})

const form = reactive<JobRequest>({
  mode: 'f',
  source: '',
  target: '',
  ignored_directories: [],
  logname: 'dedup_log.txt',
  duptype: 'case',
  error_target: null,
  novideo_target: null,
  max_errors_when_mc: 3,
  max_duration_diff_longer: 600,
  max_duration_diff_shorter: 240,
  selection_priorities: ['multichannel', 'resolution', 'fewer_errors', 'log_include', 'year_match', 'series_marker_completeness', 'closest_duration', 'recording_date'] as SelectionPriority[],
  keep_resolution_audio_variants: false,
  semantic_prefixes: [],
  remove_episode_nos: false,
  remove_spaces: false,
  replace_underscores: false,
  remove_non_episode_parens: false,
  require_identical_nfo_year: false,
  require_identical_txt_year: false,
  require_videoduration_match: false,
  discard_groups_with_distinct_episodes: false,
})

const canSubmit = computed(() => form.source.trim() !== '' && form.target.trim() !== '')

// "Discard groups with distinct episodes" depends on "Remove episode numbers":
// unchecking the prerequisite must also clear the dependent option instead of
// submitting a disabled-but-checked value.
watch(() => form.remove_episode_nos, (enabled) => {
  if (!enabled) form.discard_groups_with_distinct_episodes = false
})

const modeItems = [
  { title: 'Find Only', value: 'f' },
  { title: 'Move', value: 'm' },
]
const dupTypeItems = [
  { title: 'Case-insensitive', value: 'case' },
  { title: 'Exact name', value: 'exact' },
  { title: 'Semantic', value: 'semantic' },
  { title: 'Case + Exact', value: 'both' },
  { title: 'All types', value: 'all' },
]

const priorityLabels: Record<SelectionPriority, string> = {
  multichannel: 'Multichannel',
  resolution: 'Resolution',
  fewer_errors: 'Fewer errors',
  series_marker_completeness: 'Series marker completeness',
  log_include: 'No log_include match',
  closest_duration: 'Closest EPG duration',
  recording_date: 'Recording date',
  year_match: 'Year match',
}

function movePriority(index: number, direction: -1 | 1) {
  const target = index + direction
  if (target < 0 || target >= form.selection_priorities.length) return
  const arr = [...form.selection_priorities]
  ;[arr[index], arr[target]] = [arr[target], arr[index]]
  form.selection_priorities = arr
}

function submit() {
  emit('start', { ...form })
}
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Dedup Scan</v-card-title>
    </v-card-item>
    <v-divider />
    <v-card-text>
      <!-- Directories -->
      <div class="text-subtitle-2 text-medium-emphasis mb-2">Directories</div>
      <v-row dense>
        <v-col cols="12" md="6" class="d-flex align-center ga-2">
          <v-combobox
            v-model="form.source"
            :items="sourceSuggestions"
            label="Source"
            density="compact"
            variant="outlined"
            prepend-inner-icon="mdi-folder"
            hide-details
            autocomplete="off"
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
        <v-col cols="12" md="6">
          <v-combobox
            v-model="form.target"
            :items="targetSuggestions"
            label="Target"
            density="compact"
            variant="outlined"
            prepend-inner-icon="mdi-folder-move"
            hide-details
            autocomplete="off"
          />
        </v-col>
        <v-col cols="12">
          <v-combobox
            v-model="form.ignored_directories"
            :items="ignoredDirSuggestions"
            label="Ignored directories (optional)"
            density="compact"
            variant="outlined"
            prepend-inner-icon="mdi-folder-remove"
            hide-details="auto"
            multiple
            chips
            closable-chips
            clearable
            hint="Per-job ignore list; accepts full paths or simple directory names"
            persistent-hint
            autocomplete="off"
          />
        </v-col>
        <!-- Scan settings moved below -->
      </v-row>

      <v-divider class="my-4" />

      <!-- Scan settings -->
      <div class="text-subtitle-2 text-medium-emphasis mb-2">Scan settings</div>
      <v-row dense>
        <v-col cols="12" md="4">
          <v-select
            v-model="form.duptype"
            :items="dupTypeItems"
            item-title="title"
            item-value="value"
            label="Duplicate type"
            density="compact"
            variant="outlined"
            hide-details
          />
        </v-col>
        <v-col cols="12" md="4">
          <v-btn-toggle v-model="form.mode" mandatory color="primary" density="compact">
            <v-btn v-for="item in modeItems" :key="item.value" :value="item.value" class="text-none">
              {{ item.title }}
            </v-btn>
          </v-btn-toggle>
        </v-col>
        <v-col cols="12" md="4">
          <v-text-field
            v-model="form.logname"
            label="Log filename"
            density="compact"
            variant="outlined"
            hide-details
          />
        </v-col>
      </v-row>

      <v-divider class="my-4" />

      <!-- Error handling -->
      <div class="text-subtitle-2 text-medium-emphasis mb-2">Error handling</div>
      <v-row dense>
        <v-col cols="12" md="4">
          <v-text-field
            v-model.number="form.max_errors_when_mc"
            label="Max errors (multichannel)"
            type="number"
            density="compact"
            variant="outlined"
            min="0"
            hide-details
          >
            <template #append-inner>
              <v-tooltip location="top" max-width="300">
                <template #activator="{ props: tp }">
                  <v-icon v-bind="tp" size="small">mdi-help-circle-outline</v-icon>
                </template>
                Maximum encoding errors allowed for a multichannel recording to still be considered good.
              </v-tooltip>
            </template>
          </v-text-field>
        </v-col>
        <v-col cols="12" md="4">
          <v-text-field
            v-model.number="form.max_duration_diff_longer"
            label="Max duration +diff (sec)"
            type="number"
            density="compact"
            variant="outlined"
            min="0"
            hide-details
          >
            <template #append-inner>
              <v-tooltip location="top" max-width="300">
                <template #activator="{ props: tp }">
                  <v-icon v-bind="tp" size="small">mdi-help-circle-outline</v-icon>
                </template>
                Maximum allowed value for (video_duration - rec_duration) in seconds.
              </v-tooltip>
            </template>
          </v-text-field>
        </v-col>
        <v-col cols="12" md="4">
          <v-text-field
            v-model.number="form.max_duration_diff_shorter"
            label="Max duration -diff (sec)"
            type="number"
            density="compact"
            variant="outlined"
            min="0"
            hide-details
          >
            <template #append-inner>
              <v-tooltip location="top" max-width="300">
                <template #activator="{ props: tp }">
                  <v-icon v-bind="tp" size="small">mdi-help-circle-outline</v-icon>
                </template>
                Maximum allowed value for (rec_duration - video_duration) in seconds.
              </v-tooltip>
            </template>
          </v-text-field>
        </v-col>
      </v-row>
      <v-row dense class="mt-1">
        <v-col cols="12" md="6">
          <v-text-field
            v-model="form.error_target"
            label="Error target"
            density="compact"
            variant="outlined"
            clearable
            hide-details
            placeholder="Default: <target>/errors"
          >
            <template #append-inner>
              <v-tooltip location="top" max-width="300">
                <template #activator="{ props: tp }">
                  <v-icon v-bind="tp" size="small">mdi-help-circle-outline</v-icon>
                </template>
                Directory where duplicates with encoding errors are moved to.
              </v-tooltip>
            </template>
          </v-text-field>
        </v-col>
        <v-col cols="12" md="6">
          <v-text-field
            v-model="form.novideo_target"
            label="No-video target"
            density="compact"
            variant="outlined"
            clearable
            hide-details
            placeholder="Default: <target>/no_video"
          >
            <template #append-inner>
              <v-tooltip location="top" max-width="300">
                <template #activator="{ props: tp }">
                  <v-icon v-bind="tp" size="small">mdi-help-circle-outline</v-icon>
                </template>
                Directory where metadata files with no corresponding video are moved to.
              </v-tooltip>
            </template>
          </v-text-field>
        </v-col>
      </v-row>
      <v-row dense class="mt-1">
        <v-col cols="12" md="6">
          <v-checkbox
            v-model="form.keep_resolution_audio_variants"
            label="Keep one copy per resolution and audio format"
            density="compact"
            hide-details
          />
        </v-col>
      </v-row>

      <v-divider class="my-4" />

      <!-- Selection priorities -->
      <div class="text-subtitle-2 text-medium-emphasis mb-2">Selection priorities (top = highest)</div>
      <v-list density="compact" class="pa-0">
        <v-list-item
          v-for="(prio, idx) in form.selection_priorities"
          :key="prio"
          class="px-0"
        >
          <template #prepend>
            <span class="text-medium-emphasis mr-2" style="min-width: 20px">{{ idx + 1 }}.</span>
          </template>
          <v-list-item-title>{{ priorityLabels[prio] }}</v-list-item-title>
          <template #append>
            <v-btn
              icon="mdi-arrow-up"
              size="x-small"
              variant="text"
              :disabled="idx === 0"
              :aria-label="`${priorityLabels[prio]} nach oben verschieben`"
              @click="movePriority(idx, -1)"
            />
            <v-btn
              icon="mdi-arrow-down"
              size="x-small"
              variant="text"
              :disabled="idx === form.selection_priorities.length - 1"
              :aria-label="`${priorityLabels[prio]} nach unten verschieben`"
              @click="movePriority(idx, 1)"
            />
          </template>
        </v-list-item>
      </v-list>

      <v-divider class="my-4" />

      <!-- Semantic matching -->
      <div class="text-subtitle-2 text-medium-emphasis mb-2">Semantic matching</div>
      <v-row dense>
        <v-col cols="12" md="3">
          <v-checkbox
            v-model="form.remove_episode_nos"
            label="Remove episode numbers"
            density="compact"
            hide-details
          />
        </v-col>
        <v-col cols="12" md="3">
          <v-checkbox
            v-model="form.remove_spaces"
            label="Ignore Spaces"
            density="compact"
            hide-details
          />
        </v-col>
        <v-col cols="12" md="3">
          <v-checkbox
            v-model="form.remove_non_episode_parens"
            label="Remove non-episode parentheses"
            density="compact"
            hide-details
          />
        </v-col>
        <v-col cols="12" md="3">
          <v-checkbox
            v-model="form.replace_underscores"
            label="Replace underscores with spaces"
            density="compact"
            hide-details
          />
        </v-col>
      </v-row>

      <v-row dense class="mt-1">
        <v-col cols="12" md="3">
          <v-checkbox
            v-model="form.require_identical_nfo_year"
            label="Match identical NFO years when present"
            density="compact"
            hide-details="auto"
            hint="Missing NFO years are grouped only with other recordings missing an NFO year."
            persistent-hint
          />
        </v-col>
        <v-col cols="12" md="3">
          <v-checkbox
            v-model="form.require_identical_txt_year"
            label="Match identical TXT years when present"
            density="compact"
            hide-details="auto"
            hint="Missing TXT years are grouped only with other recordings missing a TXT year."
            persistent-hint
            />
        </v-col>
        <v-col cols="12" md="3">
          <v-checkbox
            v-model="form.require_videoduration_match"
            label="Require video duration match (5%)"
            density="compact"
            hide-details
          />
        </v-col>
      </v-row>

      <v-row dense class="mt-1">
        <v-col cols="12" md="6">
          <v-checkbox
            v-model="form.discard_groups_with_distinct_episodes"
            label="Discard groups with distinct episodes"
            density="compact"
            hide-details="auto"
            :disabled="!form.remove_episode_nos"
            :hint="form.remove_episode_nos
              ? 'Reads .txt episode ids; rejects only known different episodes, not missing metadata.'
              : 'Requires “Remove episode numbers”.'"
            persistent-hint
          />
        </v-col>
      </v-row>

      <v-row dense class="mt-1">
        <v-col cols="12">
          <v-combobox
            v-model="form.semantic_prefixes"
            :items="semanticPrefixSuggestions"
            label="Semantic prefixes (configured)"
            persistent-hint
            hint="Select configured patterns from config → Semantic Prefixes"
            density="compact"
            variant="outlined"
            multiple
            chips
            clearable
            hide-details="auto"
            autocomplete="off"
          />
        </v-col>
      </v-row>
    </v-card-text>
    <v-divider />
    <v-card-actions>
      <v-spacer />
      <v-btn
        color="primary"
        size="large"
        :disabled="!canSubmit"
        prepend-icon="mdi-play"
        @click="submit"
        class="text-none"
      >
        Start Scan
      </v-btn>
    </v-card-actions>
    <DirectoryPicker
      v-model="pickerOpen"
      :initial-path="form.source"
      :saved-paths="sourceSuggestions"
      @select="form.source = $event"
    />
  </v-card>
</template>
