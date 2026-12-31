<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import LoadState from '../components/LoadState.vue'
import MoveTranscodedConfigEditor from '../components/MoveTranscodedConfigEditor.vue'
import PageCard from '../components/PageCard.vue'
import SaveBar from '../components/SaveBar.vue'
import { useConfirm } from '../composables/useConfirm'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import { useStored } from '../composables/useStored'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import { ApiError } from '../lib/api'
import { applyConfigChanges } from '../lib/configYaml'
import type { MoveTranscodedConfig } from '../types'

const { t } = useI18n()
const { confirm } = useConfirm()
const { loadConfig, validateConfig, saveConfig } = useMoveTranscoded()
/** The server refuses the content of the file. */
const invalidFile = ref(false)
const { data, loading, saving, error, saved, loaded, load, save } = useStored<MoveTranscodedConfig>({
  load: async () => {
    invalidFile.value = false
    try {
      return await loadConfig()
    } catch (e) {
      invalidFile.value = e instanceof ApiError && e.status === 422
      throw e
    }
  },
  save: ({ yaml }) => saveConfig(yaml),
})

const mode = ref<'form' | 'yaml'>('form')
const form = ref<Record<string, unknown>>({})
const text = ref('')
/** Why the form cannot be saved. */
const invalid = ref('')

const dirty = computed(() => loaded.value && (mode.value === 'form'
  ? JSON.stringify(form.value) !== JSON.stringify(data.value?.data)
  : text.value !== data.value?.yaml))
useUnsavedChanges(dirty)

function resetEdits() {
  form.value = JSON.parse(JSON.stringify(data.value?.data ?? {}))
  text.value = data.value?.yaml ?? ''
  check.value = null
}
const edits = () => JSON.stringify([form.value, text.value])
/** Read the file again; a failed load and what is typed meanwhile keep the edits. */
async function reload(before = edits()) {
  await load()
  if (!error.value && edits() === before) resetEdits()
}
onMounted(() => reload())

const askDiscard = (reason: string) => confirm({
  title: t('confirm.discard.title'), text: t(reason), confirmLabel: t('confirm.discard.label'),
})
async function onReload() {
  if (dirty.value && !(await askDiscard('confirm.discard.textReload'))) return
  await reload()
}
async function onMode(next: 'form' | 'yaml') {
  if (next === mode.value) return
  if (dirty.value && !(await askDiscard('confirm.discard.textMode'))) return
  resetEdits()
  mode.value = next
}

async function onSave() {
  if (!data.value) return
  check.value = null
  let losesComments = false
  const yaml = mode.value === 'form'
    ? applyConfigChanges(data.value.yaml, data.value.data, form.value, () => { losesComments = true })
    : text.value
  if (losesComments && data.value.yaml.includes('#') && !(await confirm({
    title: t('transcoded.settings.commentsTitle'),
    text: t('transcoded.settings.commentsText'),
    confirmLabel: t('common.save'),
  }))) return
  const sent = edits()
  await save({ data: data.value.data, yaml })
  if (error.value) return
  // the server reads the file again: form and text must show the same content
  await reload(sent)
  if (error.value) loaded.value = false
}

const checking = ref(false)
const check = ref<{ ok: boolean; text: string } | null>(null)
async function onCheck() {
  checking.value = true
  check.value = null
  try {
    await validateConfig(text.value)
    check.value = { ok: true, text: t('transcoded.settings.valid') }
  } catch (e) {
    check.value = {
      ok: false, text: t('transcoded.settings.invalid', { reason: e instanceof Error ? e.message : String(e) }),
    }
  } finally {
    checking.value = false
  }
}
</script>

<template>
  <PageCard :title="t('nav.settings')" :subtitle="t('transcoded.settings.subtitle')">
    <template #actions>
      <v-btn-toggle
        :model-value="mode"
        density="compact"
        color="primary"
        mandatory
        :disabled="!loaded"
        :aria-label="t('transcoded.settings.view')"
        @update:model-value="onMode"
      >
        <v-btn value="form" :disabled="!loaded">{{ t('transcoded.settings.form') }}</v-btn>
        <v-btn value="yaml" :disabled="!loaded">YAML</v-btn>
      </v-btn-toggle>
      <v-btn variant="tonal" size="small" prepend-icon="mdi-refresh" :loading="loading" @click="onReload">
        {{ t('transcoded.plan.reload') }}
      </v-btn>
    </template>

    <LoadState :loading="loading" :loaded="loaded" :error="error" @retry="reload()" />
    <p v-if="invalidFile && !loaded" class="text-body-2">{{ t('transcoded.settings.brokenHint') }}</p>

    <template v-if="loaded">
      <MoveTranscodedConfigEditor v-if="mode === 'form'" v-model="form" @invalid="invalid = $event" />
      <template v-else>
        <v-textarea v-model="text" aria-label="config.yaml" rows="24" class="yaml" spellcheck="false" hide-details />
        <v-alert v-if="check" :type="check.ok ? 'success' : 'error'" variant="tonal" class="mt-3">{{ check.text }}</v-alert>
      </template>
    </template>
    <SaveBar
      :dirty="dirty"
      :loaded="loaded"
      :saving="saving"
      :saved="saved"
      :blocked="mode === 'form' && invalid ? t('transcoded.settings.blocked') : undefined"
      @save="onSave"
      @discard="resetEdits"
    >
      <v-btn v-if="mode === 'yaml'" variant="tonal" :loading="checking" :disabled="!loaded" @click="onCheck">
        {{ t('transcoded.settings.check') }}
      </v-btn>
    </SaveBar>
  </PageCard>
</template>

<style scoped>
.yaml :deep(textarea) {
  font-family: var(--mono);
  font-size: 0.8rem;
}
</style>
