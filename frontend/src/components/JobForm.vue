<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useIgnoredDirs } from '../composables/useIgnoredDirs'
import { useJobRunFields } from '../composables/useJobRunFields'
import { useRunStart } from '../composables/useRunStart'
import { readJson } from '../lib/api'
import type { JobRequest, SelectionPriority } from '../types'
import HelpButton from './HelpButton.vue'
import LoadState from './LoadState.vue'
import PageCard from './PageCard.vue'
import PathField from './PathField.vue'

const { t } = useI18n()
const { modes } = useJobRunFields('dedup')
const { starting, error, submit } = useRunStart('dedup')

const loadConfig = async <T>(name: string) => readJson<T>(await fetch(`/api/config/${name}`))
const {
  available: ignoredDirs, selected: selectedIgnored,
  loading: ignoredLoading, error: ignoredError, load: loadIgnored,
} = useIgnoredDirs(() => loadConfig('ignored_dirs'), 'dedup.configuredIgnored')

const sourceSuggestions = ref<string[]>([])
const targetSuggestions = ref<string[]>([])
const prefixSuggestions = ref<string[]>([])
onMounted(() => {
  // suggestions are optional, the fields accept any text
  loadConfig<{ source_paths?: string[]; target_paths?: string[] } | null>('path_suggestions').then((data) => {
    sourceSuggestions.value = data?.source_paths ?? []
    targetSuggestions.value = data?.target_paths ?? []
  }).catch(() => {})
  loadConfig<unknown>('semantic_prefixes').then((data) => {
    if (Array.isArray(data)) prefixSuggestions.value = data
  }).catch(() => {})
})

const form = reactive({
  mode: 'f' as JobRequest['mode'],
  source: '',
  target: '',
  logname: 'dedup_log.txt',
  duptype: 'case' as JobRequest['duptype'],
  error_target: '',
  novideo_target: '',
  selection_priorities: ['multichannel', 'resolution', 'fewer_errors', 'log_include', 'year_match', 'series_marker_completeness', 'closest_duration', 'recording_date'] as SelectionPriority[],
  keep_resolution_audio_variants: false,
  semantic_prefixes: [] as string[],
  remove_episode_nos: false,
  remove_spaces: false,
  replace_underscores: false,
  remove_non_episode_parens: false,
  require_identical_nfo_year: false,
  require_identical_txt_year: false,
  require_videoduration_match: false,
  discard_groups_with_distinct_episodes: false,
})
// kept as text: an emptied field has no number
const numbers = reactive({
  max_errors_when_mc: '3',
  max_duration_diff_longer: '600',
  max_duration_diff_shorter: '240',
})

// "Discard groups with distinct episodes" depends on "Remove episode numbers":
// unchecking the prerequisite must also clear the dependent option instead of
// submitting a disabled-but-checked value.
watch(() => form.remove_episode_nos, (enabled) => {
  if (!enabled) form.discard_groups_with_distinct_episodes = false
})

const dupTypes = computed(() => (['case', 'exact', 'semantic', 'both', 'all'] as const)
  .map((value) => ({ value, title: t(`dedup.duptype.${value}`) })))
const NUMBER_FIELDS = ['max_errors_when_mc', 'max_duration_diff_longer', 'max_duration_diff_shorter'] as const
// the server uses these only to compare names semantically, the conditions always
const SEMANTIC_OPTIONS = ['remove_episode_nos', 'remove_spaces', 'remove_non_episode_parens', 'replace_underscores'] as const
const CONDITIONS = ['require_identical_nfo_year', 'require_identical_txt_year', 'require_videoduration_match'] as const
const OPTION_HINTS: Partial<Record<typeof CONDITIONS[number], string>> = {
  require_identical_nfo_year: 'dedup.hint.require_identical_nfo_year',
  require_identical_txt_year: 'dedup.hint.require_identical_txt_year',
}

function movePriority(index: number, direction: -1 | 1) {
  const target = index + direction
  if (target < 0 || target >= form.selection_priorities.length) return
  const moved = [...form.selection_priorities]
  ;[moved[index], moved[target]] = [moved[target], moved[index]]
  form.selection_priorities = moved
}

// missing entries are named once a start was tried, then until they are fixed
const tried = ref(false)
const isCount = (text: unknown) => /^\d+$/.test(String(text ?? '').trim())
const problems = computed(() => ({
  source: form.source.trim() ? undefined : t('form.sourceRequired'),
  target: form.target.trim() ? undefined : t('form.targetRequired'),
  ...Object.fromEntries(NUMBER_FIELDS.map((key) => [key, isCount(numbers[key]) ? undefined : t('form.countRequired')])),
}) as Record<string, string | undefined>)
const problem = (key: string) => (tried.value ? problems.value[key] : undefined)

const formElement = useTemplateRef<HTMLElement>('formElement')
async function start() {
  tried.value = true
  if (Object.values(problems.value).some(Boolean)) {
    await nextTick()
    formElement.value?.querySelector('.v-input--error')?.scrollIntoView?.({ block: 'center' })
    return
  }
  const request: JobRequest = {
    ...form,
    ignored_directories: selectedIgnored.value,
    error_target: form.error_target.trim() ? form.error_target : null,
    novideo_target: form.novideo_target.trim() ? form.novideo_target : null,
    max_errors_when_mc: Number(numbers.max_errors_when_mc),
    max_duration_diff_longer: Number(numbers.max_duration_diff_longer),
    max_duration_diff_shorter: Number(numbers.max_duration_diff_shorter),
  }
  await submit(request, form.mode)
}
</script>

<template>
  <PageCard :title="t('dedup.title')">
    <div ref="formElement">
      <h3 class="section">{{ t('form.directories') }}</h3>
      <v-row dense>
        <v-col cols="12" md="6">
          <PathField
            v-model="form.source"
            :label="t('run.source')"
            :suggestions="sourceSuggestions"
            :error="problem('source')"
            :help="t('dedup.help.source')"
            icon="mdi-folder"
          />
        </v-col>
        <v-col cols="12" md="6">
          <PathField
            v-model="form.target"
            :label="t('run.target')"
            :suggestions="targetSuggestions"
            :error="problem('target')"
            :help="t('dedup.help.target')"
            icon="mdi-folder-move"
          />
        </v-col>
        <v-col cols="12">
          <LoadState :loading="ignoredLoading" :loaded="false" :error="ignoredError" @retry="loadIgnored" />
          <v-combobox
            v-model="selectedIgnored"
            :items="ignoredDirs"
            :label="t('dedup.field.ignored_directories')"
            :hint="t('dedup.hint.ignored_directories')"
            persistent-hint
            multiple
            chips
            closable-chips
            clearable
            hide-details="auto"
            autocomplete="off"
          >
            <template #append>
              <HelpButton :title="t('dedup.field.ignored_directories')" :help="t('dedup.help.ignored_directories')" />
            </template>
          </v-combobox>
        </v-col>
      </v-row>

      <h3 class="section">{{ t('form.search') }}</h3>
      <v-row dense>
        <v-col cols="12" md="4">
          <div class="d-flex align-center ga-1">
            <v-btn-toggle v-model="form.mode" mandatory class="choice" density="compact" :aria-label="t('run.mode')">
              <v-btn v-for="mode in modes" :key="mode.value" :value="mode.value">{{ mode.title }}</v-btn>
            </v-btn-toggle>
            <HelpButton :title="t('run.mode')" :help="t('dedup.help.mode')" />
          </div>
        </v-col>
        <v-col cols="12" md="4">
          <v-select v-model="form.duptype" :items="dupTypes" :label="t('dedup.field.duptype')" hide-details>
            <template #append>
              <HelpButton :title="t('dedup.field.duptype')" :help="t('dedup.help.duptype')" />
            </template>
          </v-select>
        </v-col>
        <v-col cols="12" md="4">
          <v-text-field
            v-model="form.logname"
            :label="t('dedup.field.logname')"
            :hint="t('form.logHint')"
            persistent-hint
            hide-details="auto"
          >
            <template #append>
              <HelpButton :title="t('dedup.field.logname')" :help="t('dedup.help.logname')" />
            </template>
          </v-text-field>
        </v-col>
      </v-row>

      <h3 class="section">{{ t('dedup.section.errors') }}</h3>
      <v-row dense>
        <v-col v-for="key in NUMBER_FIELDS" :key="key" cols="12" md="4">
          <v-text-field
            v-model="numbers[key]"
            :label="t(`dedup.field.${key}`)"
            :hint="t(`dedup.hint.${key}`)"
            :error-messages="problem(key)"
            type="number"
            min="0"
            step="1"
            persistent-hint
            hide-details="auto"
          >
            <template #append>
              <HelpButton :title="t(`dedup.field.${key}`)" :help="t(`dedup.help.${key}`)" />
            </template>
          </v-text-field>
        </v-col>
        <v-col cols="12" md="6">
          <PathField
            v-model="form.error_target"
            :label="t('dedup.field.error_target')"
            :suggestions="targetSuggestions"
            :hint="t('dedup.hint.error_target')"
            :help="t('dedup.help.error_target')"
            icon="mdi-folder-alert"
          />
        </v-col>
        <v-col cols="12" md="6">
          <PathField
            v-model="form.novideo_target"
            :label="t('dedup.field.novideo_target')"
            :suggestions="targetSuggestions"
            :hint="t('dedup.hint.novideo_target')"
            :help="t('dedup.help.novideo_target')"
            icon="mdi-folder-question"
          />
        </v-col>
      </v-row>

      <h3 class="section">{{ t('dedup.section.priorities') }}</h3>
      <p class="text-body-2 text-medium-emphasis mb-2">{{ t('dedup.hint.priorities') }}</p>
      <v-list density="compact" class="pa-0 priorities">
        <v-list-item v-for="(priority, index) in form.selection_priorities" :key="priority" class="px-0">
          <template #prepend>
            <span class="text-medium-emphasis mr-2 rank">{{ index + 1 }}.</span>
          </template>
          <v-list-item-title>{{ t(`dedup.priority.${priority}`) }}</v-list-item-title>
          <template #append>
            <HelpButton :title="t(`dedup.priority.${priority}`)" :help="t(`dedup.help.priority.${priority}`)" />
            <v-btn
              icon="mdi-arrow-up"
              size="x-small"
              variant="text"
              :disabled="index === 0"
              :aria-label="t('dedup.moveUp', { name: t(`dedup.priority.${priority}`) })"
              @click="movePriority(index, -1)"
            />
            <v-btn
              icon="mdi-arrow-down"
              size="x-small"
              variant="text"
              :disabled="index === form.selection_priorities.length - 1"
              :aria-label="t('dedup.moveDown', { name: t(`dedup.priority.${priority}`) })"
              @click="movePriority(index, 1)"
            />
          </template>
        </v-list-item>
      </v-list>
      <v-checkbox
        v-model="form.keep_resolution_audio_variants"
        :label="t('dedup.field.keep_resolution_audio_variants')"
        hide-details
      >
        <template #append>
          <HelpButton
            :title="t('dedup.field.keep_resolution_audio_variants')"
            :help="t('dedup.help.keep_resolution_audio_variants')"
          />
        </template>
      </v-checkbox>

      <h3 class="section">{{ t('dedup.section.semantic') }}</h3>
      <p class="text-body-2 text-medium-emphasis mb-2">
        {{ t('dedup.hint.semanticOnly', { semantic: t('dedup.duptype.semantic'), all: t('dedup.duptype.all') }) }}
      </p>
      <v-row dense>
        <v-col v-for="key in SEMANTIC_OPTIONS" :key="key" cols="12" md="6">
          <v-checkbox
            v-model="form[key]"
            :label="t(`dedup.field.${key}`)"
            hide-details
          >
            <template #append>
              <HelpButton :title="t(`dedup.field.${key}`)" :help="t(`dedup.help.${key}`)" />
            </template>
          </v-checkbox>
        </v-col>
        <v-col cols="12" md="6">
          <v-checkbox
            v-model="form.discard_groups_with_distinct_episodes"
            :label="t('dedup.field.discard_groups_with_distinct_episodes')"
            :disabled="!form.remove_episode_nos"
            :hint="form.remove_episode_nos
              ? t('dedup.hint.distinctEpisodes')
              : t('dedup.hint.needsEpisodeNumbers', { option: t('dedup.field.remove_episode_nos') })"
            persistent-hint
            hide-details="auto"
          >
            <template #append>
              <HelpButton
                :title="t('dedup.field.discard_groups_with_distinct_episodes')"
                :help="t('dedup.help.discard_groups_with_distinct_episodes')"
              />
            </template>
          </v-checkbox>
        </v-col>
        <v-col cols="12">
          <v-combobox
            v-model="form.semantic_prefixes"
            :items="prefixSuggestions"
            :label="t('dedup.field.semantic_prefixes')"
            :hint="t('dedup.hint.semantic_prefixes')"
            persistent-hint
            multiple
            chips
            closable-chips
            clearable
            hide-details="auto"
            autocomplete="off"
          >
            <template #append>
              <HelpButton :title="t('dedup.field.semantic_prefixes')" :help="t('dedup.help.semantic_prefixes')" />
            </template>
          </v-combobox>
        </v-col>
      </v-row>

      <h3 class="section">{{ t('dedup.section.conditions') }}</h3>
      <v-row dense>
        <v-col v-for="key in CONDITIONS" :key="key" cols="12" md="6">
          <v-checkbox
            v-model="form[key]"
            :label="t(`dedup.field.${key}`)"
            :hint="OPTION_HINTS[key] ? t(OPTION_HINTS[key]) : undefined"
            persistent-hint
            hide-details="auto"
          >
            <template #append>
              <HelpButton :title="t(`dedup.field.${key}`)" :help="t(`dedup.help.${key}`)" />
            </template>
          </v-checkbox>
        </v-col>
      </v-row>
    </div>

    <template #start>
      <v-alert v-if="ignoredError" type="warning" variant="tonal" class="mb-3">{{ ignoredError }}</v-alert>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <div class="d-flex justify-end">
        <v-btn
          :color="form.mode === 'm' ? 'warning' : 'primary'"
          :prepend-icon="form.mode === 'm' ? 'mdi-folder-move' : 'mdi-magnify'"
          :loading="starting"
          :disabled="ignoredLoading"
          @click="start"
        >
          {{ t(form.mode === 'm' ? 'dedup.startMove' : 'dedup.startFind') }}
        </v-btn>
      </div>
    </template>
  </PageCard>
</template>

<style scoped>
.section {
  margin: 32px 0 12px;
}
.section:first-child {
  margin-top: 0;
}
.priorities {
  max-width: 520px;
}
.rank {
  min-width: 20px;
}
</style>
