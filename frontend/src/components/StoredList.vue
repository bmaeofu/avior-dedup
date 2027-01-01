<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useStored } from '../composables/useStored'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import { jsonBody, readJson } from '../lib/api'
import HelpButton from './HelpButton.vue'
import ListEditor from './ListEditor.vue'
import LoadState from './LoadState.vue'
import PageCard from './PageCard.vue'
import SaveBar from './SaveBar.vue'

const props = defineProps<{
  title: string
  subtitle: string
  /** GET and PUT exchange `{ [field]: string[] }`. */
  url: string
  field: string
  /** Why the list must not be empty; without it an empty list may be saved. */
  required?: string
  /** Explanation shown above the list. */
  help?: string
}>()

const { t } = useI18n()
const { data, loading, saving, error, saved, loaded, load, save } = useStored<string[]>({
  load: async () => {
    const list = (await readJson<Record<string, unknown>>(await fetch(props.url)))[props.field]
    if (!Array.isArray(list)) throw new Error(t('common.badAnswer'))
    return list
  },
  save: async (items) => {
    await readJson(await fetch(props.url, { method: 'PUT', ...jsonBody({ [props.field]: items }) }))
  },
})

const items = ref<string[]>([])
const pending = ref(false)
const dirty = computed(() => loaded.value
  && (pending.value || JSON.stringify(items.value) !== JSON.stringify(data.value)))
useUnsavedChanges(dirty)

const blocked = computed(() =>
  loaded.value && items.value.length === 0 && !pending.value ? props.required : undefined)

function resetEdits() {
  items.value = [...(data.value ?? [])]
}
async function reload() {
  await load()
  resetEdits()
}
onMounted(reload)
</script>

<template>
  <PageCard :title="title" :subtitle="subtitle">
    <LoadState :loading="loading" :loaded="loaded" :error="error" @retry="reload" />
    <div v-if="loaded && help" class="d-flex justify-end mb-1">
      <HelpButton :title="title" :help="help" />
    </div>
    <ListEditor v-if="loaded" v-model="items" @update:pending="pending = $event" />
    <template #footer>
      <SaveBar
        :dirty="dirty"
        :loaded="loaded"
        :saving="saving"
        :saved="saved"
        :blocked="blocked"
        @save="save(items)"
        @discard="resetEdits"
      >
        <span v-if="loaded" class="text-body-2 text-medium-emphasis">
          {{ t('list.count', items.length) }}
        </span>
      </SaveBar>
    </template>
  </PageCard>
</template>
