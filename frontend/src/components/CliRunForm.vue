<script setup lang="ts">
import { computed, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRunStart } from '../composables/useRunStart'
import { useStored } from '../composables/useStored'
import { jsonBody, readJson } from '../lib/api'
import { buildFlags, type NumberFlag, type SwitchFlag } from '../lib/flags'
import { MODULE_PATHS } from '../lib/modules'
import type { CliInfo, CliRunRequest } from '../types'
import HelpButton from './HelpButton.vue'
import LoadState from './LoadState.vue'
import PageCard from './PageCard.vue'
import SavedPathField from './SavedPathField.vue'

/** Start form of a CLI module; the module only supplies its options. */
const props = defineProps<{
  module: 'add_rating' | 'scraper'
  title: string
  subtitle: string
  switches: SwitchFlag[]
  numbers: NumberFlag[]
  /** `--flag 1` as two arguments or `--flag=1` as one. */
  numberStyle: 'separate' | 'equals'
  defaultOutput: string
  /** Further arguments from the fields in the slot. */
  more?: string[]
  /** The fields in the slot are not ready yet. */
  waiting?: boolean
}>()

const { t } = useI18n()
const { starting, error, submit: submitRun } = useRunStart(props.module)

const source = ref('')
const output = ref(props.defaultOutput)
const extra = ref('')
const switchValues = ref<Record<string, boolean>>(
  Object.fromEntries(props.switches.map(({ flag, initial }) => [flag, initial ?? false])))
const numberValues = ref<Record<string, string>>(
  Object.fromEntries(props.numbers.map(({ flag, initial }) => [flag, initial])))

interface SelectionOptions {
  switches: Record<string, boolean>
  numbers: Record<string, string>
}

const settingsUrl = `/api/selection/settings/${props.module === 'scraper' ? 'rescrape' : 'add_rating'}`
const { data, loading, loaded, saving, saved, error: settingsError, load, save } = useStored<SelectionOptions>({
  load: async () => readJson(await fetch(settingsUrl)),
  save: async (options) => {
    await readJson(await fetch(settingsUrl, { method: 'PUT', ...jsonBody(options) }))
  },
})

async function loadOptions() {
  await load()
  if (!data.value) return
  Object.assign(switchValues.value, data.value.switches)
  Object.assign(numberValues.value, data.value.numbers)
}
onMounted(loadOptions)

function saveOptions() {
  if (!data.value) return
  // Only the server's selection fields, never paths, free text or directory operations.
  const { switches, numbers } = data.value
  return save({
    switches: Object.fromEntries(Object.keys(switches).map((flag) => [flag, switchValues.value[flag]])),
    numbers: Object.fromEntries(Object.keys(numbers).map((flag) => [flag, numberValues.value[flag].trim()])),
  })
}

const info = ref<CliInfo | null>(null)
const models = computed(() => {
  if (!info.value) return ''
  const { models, error } = info.value.llm
  const [name, ...rest] = models.map((m) => (m.ollama ? `${m.name} (Ollama)` : m.name))
  if (!name) return error ? t('form.modelError', { reason: error }) : t('form.modelNone')
  const chain = rest.length ? t('form.modelFallback', { name, fallback: rest.join(', ') }) : t('form.model', { name })
  return error ? t('form.modelSkipped', { chain, reason: error }) : chain
})
const sourceMissing = ref(false)
const sourceSection = useTemplateRef<HTMLElement>('sourceSection')

onMounted(async () => {
  try {
    info.value = await readJson<CliInfo>(await fetch(`${MODULE_PATHS[props.module].api}/info`))
  } catch {
    // Build/LLM info is optional; the form still works.
  }
})

watch(source, () => { sourceMissing.value = false })
const isBlocked = (option: SwitchFlag) =>
  option.requires !== undefined && !switchValues.value[option.requires]
/** Options that are not saved for selected files stand in a group of their own. */
const groups = computed(() => {
  const saved = data.value?.switches
  if (!saved) return [{ title: '', options: props.switches }]
  return [
    { title: '', options: props.switches.filter(({ flag }) => flag in saved) },
    { title: t('form.directoryOnly'), options: props.switches.filter(({ flag }) => !(flag in saved)) },
  ].filter((group) => group.options.length > 0)
})
watch(switchValues, (values) => {
  for (const option of props.switches) {
    if (isBlocked(option) && values[option.flag]) values[option.flag] = false
  }
}, { deep: true })

async function submit() {
  if (!source.value.trim()) {
    sourceMissing.value = true
    sourceSection.value?.scrollIntoView?.({ block: 'center' })
    return
  }
  const request: CliRunRequest = {
    source_dir: source.value.trim(),
    output_file: output.value.trim() || props.defaultOutput,
    flags: buildFlags({
      switches: switchValues.value,
      off: Object.fromEntries(props.switches.map(({ flag, off }) => [flag, off])),
      numbers: numberValues.value,
      order: {
        switches: props.switches.map(({ flag }) => flag),
        numbers: props.numbers.map(({ flag }) => flag),
      },
      style: props.numberStyle,
      extra: extra.value,
      more: props.more,
    }),
  }
  await submitRun(request)
}
</script>

<template>
  <PageCard :title="title" :subtitle="subtitle">
    <template v-if="info" #subtitle>
      <div class="text-caption text-medium-emphasis">
        <template v-if="info.movie_nfo_lib">movie_nfo_lib {{ info.movie_nfo_lib }} · </template>
        {{ models }}
      </div>
    </template>

    <section ref="sourceSection">
      <h3 class="mb-3">{{ t('form.source') }}</h3>
      <SavedPathField
        v-model="source"
        :module="module"
        :label="t('form.sourceDir')"
        :error="sourceMissing ? t('form.sourceMissing') : undefined"
        :help="t('form.help.sourceDir')"
      />
    </section>

    <h3 class="mt-8">{{ t('form.options') }}</h3>
    <div
      v-for="group in groups"
      :key="group.title"
      :role="group.title ? 'group' : undefined"
      :aria-label="group.title || undefined"
      :class="{ 'mt-5': group.title }"
    >
      <template v-if="group.title">
        <h4>{{ group.title }}</h4>
        <p class="text-body-2 text-medium-emphasis mb-1">{{ t('form.directoryOnlyHint') }}</p>
      </template>
      <v-row dense>
        <v-col v-for="option in group.options" :key="option.flag" cols="12" md="6" class="py-0">
          <v-checkbox
            v-model="switchValues[option.flag]"
            :label="option.label"
            :disabled="loading || isBlocked(option)"
            :hint="isBlocked(option) ? t('form.requires', { flag: option.requires }) : undefined"
            persistent-hint
            hide-details="auto"
          >
            <template v-if="option.help" #append>
              <HelpButton :title="option.label" :help="option.help" />
            </template>
          </v-checkbox>
        </v-col>
      </v-row>
    </div>

    <h3 class="mt-8 mb-3">{{ t('form.numbers') }}</h3>
    <v-row dense>
      <v-col v-for="option in numbers" :key="option.flag" cols="12" md="6" lg="4" class="pb-4">
        <v-text-field
          v-model="numberValues[option.flag]"
          :disabled="loading"
          :label="option.label"
          :hint="option.hint"
          :placeholder="t('form.programDefault')"
          type="number"
          step="any"
          persistent-placeholder
          persistent-hint
          hide-details="auto"
        >
          <template v-if="option.help" #append>
            <HelpButton :title="option.label" :help="option.help" />
          </template>
        </v-text-field>
      </v-col>
    </v-row>

    <LoadState :loading="loading" :loaded="loaded" :error="settingsError" @retry="loadOptions" />
    <div class="d-flex align-center flex-wrap ga-3 mt-2">
      <v-btn variant="tonal" prepend-icon="mdi-content-save" :disabled="!loaded" :loading="saving" @click="saveOptions">
        {{ t('form.saveSelection') }}
      </v-btn>
      <span v-if="saved" role="status" class="text-success">{{ t('common.saved') }}</span>
      <span class="text-body-2 text-medium-emphasis">{{ t('form.selectionHint') }}</span>
    </div>

    <slot />

    <h3 class="mt-8 mb-3">{{ t('form.output') }}</h3>
    <v-row dense>
      <v-col cols="12" md="6">
        <v-text-field
          v-model="output"
          :label="t('form.outputName')"
          :hint="t('form.outputHint')"
          persistent-hint
          hide-details="auto"
        >
          <template #append>
            <HelpButton :title="t('form.outputName')" :help="t('form.help.outputName')" />
          </template>
        </v-text-field>
      </v-col>
      <v-col cols="12" md="6">
        <v-text-field
          v-model="extra"
          :label="t('form.extraFlags')"
          :hint="t('form.extraHint')"
          persistent-hint
          hide-details="auto"
        >
          <template #append>
            <HelpButton :title="t('form.extraFlags')" :help="t('form.help.extraFlags')" />
          </template>
        </v-text-field>
      </v-col>
    </v-row>

    <template #start>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <div class="d-flex justify-end">
        <v-btn
          color="primary"
          prepend-icon="mdi-play"
          :loading="starting"
          :disabled="waiting || loading"
          @click="submit"
        >
          {{ t('form.start') }}
        </v-btn>
      </div>
    </template>
  </PageCard>
</template>
