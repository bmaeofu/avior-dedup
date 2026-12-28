<script setup lang="ts">
import { onMounted, onUnmounted, ref, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { useModuleRuns } from '../composables/useModuleRuns'
import { readJson } from '../lib/api'
import { buildFlags, type NumberFlag, type SwitchFlag } from '../lib/flags'
import { MODULE_PATHS, runPath } from '../lib/modules'
import type { CliInfo } from '../types'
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
const router = useRouter()
const { start } = useModuleRuns(props.module)

const source = ref('')
const output = ref(props.defaultOutput)
const extra = ref('')
const switchValues = ref<Record<string, boolean>>(
  Object.fromEntries(props.switches.map(({ flag, initial }) => [flag, initial ?? false])))
const numberValues = ref<Record<string, string>>(
  Object.fromEntries(props.numbers.map(({ flag, initial }) => [flag, initial])))

const info = ref<CliInfo | null>(null)
const sourceMissing = ref(false)
const error = ref<string | null>(null)
const starting = ref(false)
const sourceSection = useTemplateRef<HTMLElement>('sourceSection')

let left = false
onUnmounted(() => { left = true })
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
watch(switchValues, (values) => {
  for (const option of props.switches) {
    if (isBlocked(option) && values[option.flag]) values[option.flag] = false
  }
}, { deep: true })

async function submit() {
  if (starting.value) return
  error.value = null
  if (!source.value.trim()) {
    sourceMissing.value = true
    sourceSection.value?.scrollIntoView?.({ block: 'center' })
    return
  }
  starting.value = true
  try {
    const runId = await start({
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
    })
    if (runId !== null && !left) await router.push(runPath(props.module, runId))
  } catch (e) {
    error.value = t('form.startFailed', { reason: e instanceof Error ? e.message : String(e) })
  } finally {
    starting.value = false
  }
}
</script>

<template>
  <PageCard :title="title" :subtitle="subtitle">
    <template v-if="info" #subtitle>
      <div class="text-caption text-medium-emphasis">
        <template v-if="info.movie_nfo_lib">movie_nfo_lib {{ info.movie_nfo_lib }} · </template>
        {{ t('form.models', { models: info.llm_models }) }}
      </div>
    </template>

    <section ref="sourceSection">
      <h3 class="text-subtitle-2 text-medium-emphasis mb-3">{{ t('form.source') }}</h3>
      <SavedPathField
        v-model="source"
        :module="module"
        :label="t('form.sourceDir')"
        :error="sourceMissing ? t('form.sourceMissing') : undefined"
      />
    </section>

    <h3 class="text-subtitle-2 text-medium-emphasis mt-6 mb-2">{{ t('form.options') }}</h3>
    <v-row dense>
      <v-col v-for="option in switches" :key="option.flag" cols="12" md="6">
        <v-checkbox
          v-model="switchValues[option.flag]"
          :label="option.label"
          :disabled="isBlocked(option)"
          :hint="isBlocked(option) ? t('form.requires', { flag: option.requires }) : undefined"
          persistent-hint
          hide-details="auto"
        />
      </v-col>
    </v-row>

    <h3 class="text-subtitle-2 text-medium-emphasis mt-6 mb-3">{{ t('form.numbers') }}</h3>
    <v-row dense>
      <v-col v-for="option in numbers" :key="option.flag" cols="12" md="6" lg="4" class="pb-3">
        <v-text-field
          v-model="numberValues[option.flag]"
          :label="option.label"
          :hint="option.hint"
          :placeholder="t('form.programDefault')"
          type="number"
          step="any"
          persistent-placeholder
          persistent-hint
          hide-details="auto"
        />
      </v-col>
    </v-row>

    <slot />

    <h3 class="text-subtitle-2 text-medium-emphasis mt-6 mb-3">{{ t('form.output') }}</h3>
    <v-row dense>
      <v-col cols="12" md="6">
        <v-text-field
          v-model="output"
          :label="t('form.outputName')"
          :hint="t('form.outputHint')"
          persistent-hint
          hide-details="auto"
        />
      </v-col>
      <v-col cols="12" md="6">
        <v-text-field
          v-model="extra"
          :label="t('form.extraFlags')"
          :hint="t('form.extraHint')"
          persistent-hint
          hide-details="auto"
        />
      </v-col>
    </v-row>

    <template #footer>
      <v-alert v-if="error" type="error" variant="tonal" class="mt-4">{{ error }}</v-alert>
      <div class="d-flex justify-end mt-4">
        <v-btn
          color="primary"
          prepend-icon="mdi-play"
          :loading="starting"
          :disabled="waiting"
          @click="submit"
        >
          {{ t('form.start') }}
        </v-btn>
      </div>
    </template>
  </PageCard>
</template>
