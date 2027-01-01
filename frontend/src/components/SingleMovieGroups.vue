<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref, useTemplateRef } from 'vue'
import { useI18n } from 'vue-i18n'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import type { MoveTranscodedSingleMovieGroup as Group } from '../types'
import HelpButton from './HelpButton.vue'
import LoadState from './LoadState.vue'

/** Suggestions for folders that hold one movie each and belong together. */
defineProps<{ busy: boolean }>()
const emit = defineEmits<{ start: [targets: Record<string, string>] }>()

const { t } = useI18n()
const { loadSingleMovieGroups } = useMoveTranscoded()

const groups = ref<Group[]>([])
const loading = ref<'plain' | 'llm' | null>(null)
const loaded = ref(false)
const error = ref<string | null>(null)
const selected = reactive<Record<string, boolean>>({})
const targets = reactive<Record<string, string | null>>({})

/**
 * A suggestion changed by the language model arrives with a new id. The run
 * computes its groups without the model, so it only knows the plain id of the
 * same folders.
 */
function withPlainIds(reviewed: Group[], plain: Group[]): Group[] {
  const key = (group: Group) =>
    JSON.stringify([group.root, ...group.directories.map((dir) => dir.name).sort()])
  const ids = new Map(plain.map((group) => [key(group), group.id]))
  return reviewed.map((group) => ({ ...group, id: ids.get(key(group)) ?? group.id }))
}

async function load(kind: 'plain' | 'llm') {
  loading.value = kind
  error.value = null
  try {
    const plain = await loadSingleMovieGroups()
    const fresh = kind === 'llm' ? withPlainIds(await loadSingleMovieGroups(true), plain) : plain
    const before = new Map(groups.value.map((group) => [group.id, group.proposed_target]))
    for (const group of fresh) {
      // only a target typed in by hand survives a new suggestion
      if (!before.has(group.id) || targets[group.id] === before.get(group.id)) {
        targets[group.id] = group.proposed_target
      }
    }
    const ids = new Set(fresh.map((group) => group.id))
    for (const id of Object.keys(targets)) {
      if (ids.has(id)) continue
      delete targets[id]
      delete selected[id]
    }
    groups.value = fresh
    loaded.value = true
  } catch (e) {
    error.value = t('common.loadFailed', { reason: e instanceof Error ? e.message : String(e) })
  } finally {
    loading.value = null
  }
}
onMounted(() => load('plain'))

const chosen = computed(() => groups.value.filter((group) => selected[group.id]))
const targetOf = (group: Group) => (targets[group.id] ?? '').trim()
const tried = ref(false)
const isMissing = (group: Group) => tried.value && selected[group.id] && !targetOf(group)

const list = useTemplateRef<HTMLElement>('list')
async function start() {
  tried.value = true
  if (chosen.value.some((group) => !targetOf(group))) {
    await nextTick()
    list.value?.querySelector('.v-input--error')?.scrollIntoView?.({ block: 'center' })
    return
  }
  emit('start', Object.fromEntries(chosen.value.map((group) => [group.id, targetOf(group)])))
}
const moviesOf = (dir: Group['directories'][number]) => (dir.movies?.length ? dir.movies : [dir.movie]).join(', ')
</script>

<template>
  <div>
    <div class="d-flex flex-wrap ga-2 mb-3">
      <v-btn variant="tonal" prepend-icon="mdi-refresh" :loading="loading === 'plain'" :disabled="!!loading" @click="load('plain')">
        {{ t('transcoded.single.reload') }}
      </v-btn>
      <v-btn variant="tonal" prepend-icon="mdi-creation" :loading="loading === 'llm'" :disabled="!!loading" @click="load('llm')">
        {{ t('transcoded.single.llm') }}
      </v-btn>
    </div>
    <p v-if="loading === 'llm'" role="status" class="text-body-2">{{ t('transcoded.single.llmWait') }}</p>
    <LoadState :loading="!!loading" :loaded="true" :error="error" @retry="load('plain')" />
    <p v-if="loaded && !loading && !groups.length" class="text-body-2 text-medium-emphasis">
      {{ t('transcoded.single.none') }}
    </p>

    <div ref="list">
      <v-sheet v-for="group in groups" :key="group.id" border class="pa-3 mb-3">
        <div class="d-flex flex-wrap align-center ga-2 mb-2">
          <v-checkbox v-model="selected[group.id]" :label="`${group.root}: ${group.proposed_target}`" hide-details />
          <v-chip size="small" variant="tonal">{{ t('transcoded.single.folders', group.directories.length) }}</v-chip>
          <v-chip v-if="!group.target_exists" size="small" color="info" variant="tonal">
            {{ t('transcoded.single.newFolder') }}
          </v-chip>
        </div>
        <p v-if="group.llm_reason" class="text-body-2">
          {{ t('transcoded.single.llmReason', { reason: group.llm_reason }) }}
        </p>
        <v-combobox
          v-model="targets[group.id]"
          :items="group.target_options"
          :label="t('transcoded.single.target')"
          :error-messages="isMissing(group) ? t('transcoded.single.targetRequired') : undefined"
          hide-details="auto"
          autocomplete="off"
          class="mb-2"
        >
          <template #append>
            <HelpButton :title="t('transcoded.single.target')" :help="t('transcoded.single.targetHelp')" />
          </template>
        </v-combobox>
        <ul class="text-body-2">
          <li v-for="dir in group.directories" :key="dir.name">
            {{ dir.name }}
            <span class="text-medium-emphasis">({{ moviesOf(dir) }}, {{ t('transcoded.single.siblings', dir.siblings) }})</span>
          </li>
        </ul>
      </v-sheet>
    </div>

    <v-btn color="warning" prepend-icon="mdi-folder-move" :disabled="busy || !!loading || chosen.length === 0" @click="start">
      {{ t('transcoded.single.start', { n: chosen.length }) }}
    </v-btn>
  </div>
</template>

<style scoped>
ul {
  padding-left: 20px;
  overflow-wrap: anywhere;
}
</style>
