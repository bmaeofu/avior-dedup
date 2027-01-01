<script setup lang="ts">
import { onMounted, ref, computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useConfig } from '../composables/useConfig'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import HelpButton from './HelpButton.vue'
import ListEditor from './ListEditor.vue'
import LoadState from './LoadState.vue'
import SaveBar from './SaveBar.vue'

const props = defineProps<{
  configName: string
  columns?: number
}>()

const { t } = useI18n()

const HELP_KEYS: Record<string, string> = {
  ignored_files: 'dedup.help.ignored_files',
  ignored_dirs: 'dedup.help.ignored_dirs',
  semantic_prefixes: 'dedup.help.semantic_prefixes',
  episode_keywords: 'dedup.help.episode_keywords',
  path_suggestions: 'dedup.help.path_suggestions',
  searchmove_paths: 'searchmove.help.paths',
  searchmove_ignored_dirs: 'searchmove.help.ignoredDirs',
}
const TITLE_KEYS: Record<string, string> = {
  ignored_files: 'dedup.settings.ignoredFiles',
  ignored_dirs: 'nav.ignoredDirs',
  semantic_prefixes: 'dedup.field.semantic_prefixes',
  episode_keywords: 'dedup.settings.episodes',
  path_suggestions: 'path.suggestions',
  searchmove_paths: 'searchmove.help.pathsTitle',
  searchmove_ignored_dirs: 'searchmove.help.ignoredDirsTitle',
}
const FIELD_HELP_KEYS: Record<string, Record<string, string>> = {
  episode_keywords: {
    series_keep_episode_nos: 'list.help.seriesKeepEpisodeNos',
    episode_keep_keywords: 'list.help.episodeKeepKeywords',
    episode_keep_keywords_years: 'list.help.episodeKeepKeywordsYears',
  },
  path_suggestions: {
    source_paths: 'list.help.sourcePaths',
    target_paths: 'list.help.targetPaths',
  },
  searchmove_paths: {
    source_paths: 'list.help.sourcePaths',
    dest_paths: 'list.help.targetPaths',
  },
}
const helpKey = computed(() => HELP_KEYS[props.configName])
const titleKey = computed(() => TITLE_KEYS[props.configName] ?? 'nav.settings')
function fieldHelp(key: string): string | undefined {
  const path = FIELD_HELP_KEYS[props.configName]?.[key] ?? helpKey.value
  return path ? t(path) : undefined
}

const dictKeys = computed(() => {
  if (!localData.value || !isDict.value) return []
  return Object.keys(localData.value)
})

const leftKeys = computed(() => dictKeys.value.filter((_, i) => i % 2 === 0))
const rightKeys = computed(() => dictKeys.value.filter((_, i) => i % 2 === 1))

const { data, loading, saving, error, saved, loaded, load, save } = useConfig(props.configName)
const localData = ref<any>(null)
// original type per scalar dict key — a text field always yields strings,
// but numbers and booleans must round-trip as numbers and booleans
const originalTypes = ref<Record<string, string>>({})

async function reload() {
  await load()
  resetEdits()
}
onMounted(reload)

// list editors holding text that is not part of their list yet, by config key
const pending = ref<Record<string, boolean>>({})
const dirty = computed(() => loaded.value && (
  Object.values(pending.value).some(Boolean)
  || JSON.stringify(localData.value) !== JSON.stringify(data.value)))
useUnsavedChanges(dirty)

/** (Re)start editing from the stored content. */
function resetEdits() {
  const val = data.value
  if (val !== null) {
    localData.value = JSON.parse(JSON.stringify(val))
    const types: Record<string, string> = {}
    if (localData.value && typeof localData.value === 'object' && !Array.isArray(localData.value)) {
      for (const [key, value] of Object.entries(localData.value)) {
        types[key] = typeof value
      }
    }
    originalTypes.value = types
  }
}

const isDict = computed(() =>
  localData.value !== null && typeof localData.value === 'object' && !Array.isArray(localData.value)
)

const isList = computed(() => Array.isArray(localData.value))

function updateList(newVal: string[]) {
  localData.value = newVal
}

function updateDictKey(key: string, newVal: string[]) {
  localData.value[key] = newVal
}

function setDictValue(key: string, raw: unknown): void {
  const kind = originalTypes.value[key]
  if (kind === 'number') {
    const num = typeof raw === 'string' ? Number(raw) : Number(raw)
    localData.value[key] = raw === '' || Number.isNaN(num) ? raw : num
  } else if (kind === 'boolean') {
    localData.value[key] = typeof raw === 'string' ? raw === 'true' : Boolean(raw)
  } else {
    localData.value[key] = raw
  }
}

function handleSave() {
  save(localData.value)
}
</script>

<template>
  <div>
    <LoadState :loading="loading" :loaded="loaded" :error="error" @retry="reload" />

    <template v-if="localData !== null && isList">
      <div v-if="helpKey" class="d-flex justify-end mb-1">
        <HelpButton :title="t(titleKey)" :help="t(helpKey)" />
      </div>
      <ListEditor :model-value="localData" @update:model-value="updateList" @update:pending="pending.list = $event" />
    </template>

    <template v-else-if="localData !== null && isDict && columns === 2">
      <div class="d-flex ga-4 flex-column flex-md-row align-start">
        <div class="flex-1-1-0">
          <div v-for="key in leftKeys" :key="key" class="mb-4">
            <ListEditor
              v-if="Array.isArray(localData[key])"
              :model-value="localData[key]"
              @update:model-value="(v: string[]) => updateDictKey(key, v)"
              @update:pending="pending[key] = $event"
              :label="key"
              :help="fieldHelp(key)"
            />
            <v-text-field
              v-else
              :model-value="localData[key]"
              :label="key"
              @update:model-value="(v: unknown) => setDictValue(String(key), v)"
            >
              <template v-if="fieldHelp(key)" #append>
                <HelpButton :title="String(key)" :help="fieldHelp(key)!" />
              </template>
            </v-text-field>
          </div>
        </div>
        <div class="flex-1-1-0">
          <div v-for="key in rightKeys" :key="key" class="mb-4">
            <ListEditor
              v-if="Array.isArray(localData[key])"
              :model-value="localData[key]"
              @update:model-value="(v: string[]) => updateDictKey(key, v)"
              @update:pending="pending[key] = $event"
              :label="key"
              :help="fieldHelp(key)"
            />
            <v-text-field
              v-else
              :model-value="localData[key]"
              :label="key"
              @update:model-value="(v: unknown) => setDictValue(String(key), v)"
            >
              <template v-if="fieldHelp(key)" #append>
                <HelpButton :title="String(key)" :help="fieldHelp(key)!" />
              </template>
            </v-text-field>
          </div>
        </div>
      </div>
    </template>

    <template v-else-if="localData !== null && isDict">
      <div v-for="(value, key) in localData" :key="key" class="mb-4">
        <ListEditor
          v-if="Array.isArray(value)"
          :model-value="localData[key]"
          @update:model-value="(v: string[]) => updateDictKey(String(key), v)"
          @update:pending="pending[key] = $event"
          :label="String(key)"
          :help="fieldHelp(String(key))"
        />
            <v-text-field
              v-else
              :model-value="localData[key]"
              :label="String(key)"
              @update:model-value="(v: unknown) => setDictValue(String(key), v)"
            >
              <template v-if="fieldHelp(String(key))" #append>
                <HelpButton :title="String(key)" :help="fieldHelp(String(key))!" />
              </template>
            </v-text-field>
      </div>
    </template>

    <SaveBar
      :dirty="dirty"
      :loaded="loaded"
      :saving="saving"
      :saved="saved"
      @save="handleSave"
      @discard="resetEdits"
    />
  </div>
</template>
