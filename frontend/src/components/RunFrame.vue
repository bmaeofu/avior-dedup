<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { useFormat } from '../composables/useFormat'
import { useModuleRuns } from '../composables/useModuleRuns'
import type { HistoryModule } from '../lib/confirmRules'
import { MODULE_PATHS, runPath } from '../lib/modules'
import type { RunHistoryEntry } from '../types'
import RunStatus from './RunStatus.vue'

/** What the page of a run has in common in every module; the slot shows its work. */
const props = defineProps<{
  module: HistoryModule
  runId: number
  run: RunHistoryEntry | null
  /** Why loading failed, or why the run failed if the history does not say. */
  error: string | null
  notFound: boolean
  reconnecting: boolean
  details: { label: string; value: string }[]
  cancel: () => Promise<void>
  /** Offer these modes when repeating instead of starting right away. */
  repeatModes?: { title: string; value: string }[]
}>()

const { t } = useI18n()
const { dateTime } = useFormat()
const router = useRouter()
const { repeat } = useModuleRuns(props.module)

const busy = ref(false)
const actionError = ref<string | null>(null)
const failureReason = computed(() => {
  if (props.run?.status !== 'failed') return ''
  const stored = props.run.summary?.error
  const reason = typeof stored === 'string' ? stored : props.error ?? ''
  const exitCode = /^exit code (-?\d+)$/.exec(reason)
  return exitCode ? t('run.exitCode', { code: exitCode[1] }) : reason
})
const isRunning = computed(() => props.run?.status === 'running')

// counts up when another run is shown or the page is left: late answers to an
// action belong to the run it was started on
let view = 0
onUnmounted(() => { view++ })
watch(() => props.runId, () => {
  view++
  busy.value = false
  actionError.value = null
})

async function act(action: (isCurrent: () => boolean) => Promise<void>, failure: string) {
  if (busy.value) return
  const started = view
  const isCurrent = () => view === started
  busy.value = true
  actionError.value = null
  try {
    await action(isCurrent)
  } catch (e) {
    if (isCurrent()) actionError.value = t(failure, { reason: e instanceof Error ? e.message : String(e) })
  } finally {
    if (isCurrent()) busy.value = false
  }
}

const onCancel = () => act(() => props.cancel(), 'run.cancelFailed')

const onRepeat = (mode?: string) => act(async (isCurrent) => {
  if (!props.run) return
  const runId = await repeat(props.run, mode)
  if (runId !== null && isCurrent()) await router.push(runPath(props.module, runId))
}, 'run.repeatFailed')
</script>

<template>
  <v-card class="page-card">
    <div class="d-flex flex-wrap align-center ga-3 px-4 py-3">
      <h2 class="card-title">{{ t('run.title', { id: Number.isNaN(runId) ? '?' : runId }) }}</h2>
      <RunStatus v-if="run" :status="run.status" />
      <v-spacer />
      <v-btn
        v-if="isRunning && run?.mode !== 'selection'"
        color="error"
        variant="tonal"
        size="small"
        prepend-icon="mdi-stop"
        :loading="busy"
        @click="onCancel"
      >
        {{ t('run.cancel') }}
      </v-btn>
      <v-menu v-else-if="run && run.mode !== 'selection' && repeatModes">
        <template #activator="{ props: menu }">
          <v-btn
            v-bind="menu"
            variant="tonal"
            size="small"
            prepend-icon="mdi-repeat"
            append-icon="mdi-menu-down"
            :loading="busy"
          >
            {{ t('run.repeat') }}
          </v-btn>
        </template>
        <v-list density="compact">
          <v-list-item
            v-for="mode in repeatModes"
            :key="mode.value"
            :title="mode.title"
            @click="onRepeat(mode.value)"
          />
        </v-list>
      </v-menu>
      <v-btn
        v-else-if="run && run.mode !== 'selection'"
        variant="tonal"
        size="small"
        prepend-icon="mdi-repeat"
        :loading="busy"
        @click="onRepeat()"
      >
        {{ t('run.repeat') }}
      </v-btn>
    </div>
    <v-divider />

    <v-card-text>
      <v-alert v-if="notFound" type="warning" variant="tonal">{{ t('run.notFound') }}</v-alert>
      <v-alert v-else-if="!run && error" type="error" variant="tonal">
        {{ t('run.loadFailed', { reason: error }) }}
      </v-alert>
      <v-alert v-if="failureReason" type="error" variant="tonal" class="mb-3">
        {{ t('run.failedBecause', { reason: failureReason }) }}
      </v-alert>
      <!-- the server marks runs it finds unfinished after a restart -->
      <v-alert v-else-if="run?.status === 'failed'" type="error" variant="tonal" class="mb-3">
        {{ t('run.interrupted') }}
      </v-alert>
      <v-alert v-if="actionError" type="error" variant="tonal" class="mb-3">{{ actionError }}</v-alert>
      <v-alert v-if="reconnecting" type="warning" variant="tonal" density="compact" class="mb-3">
        {{ t('run.reconnecting') }}
      </v-alert>

      <template v-if="run">
        <dl class="run-details mb-4">
          <dt class="text-medium-emphasis">{{ t('run.started') }}</dt>
          <dd>{{ dateTime(run.created_at) }}</dd>
          <dt class="text-medium-emphasis">{{ t('run.finished') }}</dt>
          <dd>{{ dateTime(run.finished_at) }}</dd>
          <template v-for="detail in details" :key="detail.label">
            <dt class="text-medium-emphasis">{{ detail.label }}</dt>
            <dd>{{ detail.value || '–' }}</dd>
          </template>
        </dl>
        <slot :run="run" :running="isRunning" />
      </template>
      <div v-else-if="!error && !notFound" class="text-medium-emphasis">{{ t('run.loading') }}</div>

      <v-btn
        class="mt-4 ml-n3"
        variant="text"
        size="small"
        prepend-icon="mdi-arrow-left"
        :to="`${MODULE_PATHS[module].page}/runs`"
        exact
      >
        {{ t('run.back') }}
      </v-btn>
    </v-card-text>
  </v-card>
</template>

<style scoped>
.run-details {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 16px;
}
.run-details dd {
  white-space: pre-line;
  word-break: break-word;
}
</style>
