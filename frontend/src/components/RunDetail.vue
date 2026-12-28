<script setup lang="ts">
import { computed, onUnmounted, ref, toRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { useFormat } from '../composables/useFormat'
import { useModuleRuns } from '../composables/useModuleRuns'
import { useRunDetailStream } from '../composables/useRunDetailStream'
import { MODULE_PATHS, runPath } from '../lib/modules'
import type { RunHistoryEntry } from '../types'
import RunLog from './RunLog.vue'
import RunStatus from './RunStatus.vue'

const props = defineProps<{
  module: 'add_rating' | 'scraper' | 'move_transcoded'
  runId: number
  details: (run: RunHistoryEntry) => { label: string; value: string }[]
}>()

const { t } = useI18n()
const { dateTime } = useFormat()
const router = useRouter()
const { repeat, cancel, load, stream } = useModuleRuns(props.module)
const { run, lines, error, notFound, reconnecting } =
  useRunDetailStream(toRef(props, 'runId'), load, stream)

const busy = ref(false)
const actionError = ref<string | null>(null)
const failureReason = computed(() => {
  if (run.value?.status !== 'failed') return ''
  const stored = run.value.summary?.error
  const reason = typeof stored === 'string' ? stored : error.value ?? ''
  const exitCode = /^exit code (-?\d+)$/.exec(reason)
  return exitCode ? t('run.exitCode', { code: exitCode[1] }) : reason
})
const isRunning = computed(() => run.value?.status === 'running')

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

const onCancel = () => act(() => cancel(props.runId), 'run.cancelFailed')

const onRepeat = () => act(async (isCurrent) => {
  if (!run.value) return
  const runId = await repeat(run.value)
  if (runId !== null && isCurrent()) await router.push(runPath(props.module, runId))
}, 'run.repeatFailed')
</script>

<template>
  <v-card>
    <div class="d-flex flex-wrap align-center ga-3 px-4 py-3">
      <v-card-title class="pa-0">{{ t('run.title', { id: Number.isNaN(runId) ? '?' : runId }) }}</v-card-title>
      <RunStatus v-if="run" :status="run.status" />
      <v-spacer />
      <v-btn
        v-if="isRunning"
        color="error"
        variant="tonal"
        size="small"
        prepend-icon="mdi-stop"
        :loading="busy"
        @click="onCancel"
      >
        {{ t('run.cancel') }}
      </v-btn>
      <v-btn
        v-else-if="run"
        variant="tonal"
        size="small"
        prepend-icon="mdi-repeat"
        :loading="busy"
        @click="onRepeat"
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
      <v-alert v-if="actionError" type="error" variant="tonal" class="mb-3">{{ actionError }}</v-alert>
      <v-alert v-if="reconnecting" type="warning" variant="tonal" density="compact" class="mb-3">
        {{ t('job.reconnecting') }}
      </v-alert>

      <template v-if="run">
        <dl class="details mb-4">
          <dt class="text-medium-emphasis">{{ t('run.started') }}</dt>
          <dd>{{ dateTime(run.created_at) }}</dd>
          <dt class="text-medium-emphasis">{{ t('run.finished') }}</dt>
          <dd>{{ dateTime(run.finished_at) }}</dd>
          <template v-for="detail in details(run)" :key="detail.label">
            <dt class="text-medium-emphasis">{{ detail.label }}</dt>
            <dd>{{ detail.value || '–' }}</dd>
          </template>
        </dl>

        <div class="text-subtitle-2 text-medium-emphasis mb-2">{{ t('run.log') }}</div>
        <!-- a new run starts at the end of its own log -->
        <RunLog :key="runId" :lines="lines" :running="isRunning" />
      </template>
      <div v-else-if="!error && !notFound" class="text-medium-emphasis">{{ t('run.loading') }}</div>

      <v-btn
        class="mt-4"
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
.details {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 16px;
}
.details dd {
  word-break: break-word;
}
</style>
