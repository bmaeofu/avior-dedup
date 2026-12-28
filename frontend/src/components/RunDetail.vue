<script setup lang="ts">
import { computed, toRef } from 'vue'
import { useI18n } from 'vue-i18n'
import { useModuleRuns } from '../composables/useModuleRuns'
import { useRunDetailStream } from '../composables/useRunDetailStream'
import type { RunHistoryEntry } from '../types'
import RunFrame from './RunFrame.vue'
import RunLog from './RunLog.vue'

/** Page of a run of a CLI module: its captured output. */
const props = defineProps<{
  module: 'add_rating' | 'scraper' | 'move_transcoded'
  runId: number
  details: (run: RunHistoryEntry) => { label: string; value: string }[]
}>()

const { t } = useI18n()
const { cancel, load, stream } = useModuleRuns(props.module)
const { run, lines, error, notFound, reconnecting } =
  useRunDetailStream(toRef(props, 'runId'), load, stream)
const shownDetails = computed(() => (run.value ? props.details(run.value) : []))
</script>

<template>
  <RunFrame
    :module="module"
    :run-id="runId"
    :run="run"
    :error="error"
    :not-found="notFound"
    :reconnecting="reconnecting"
    :details="shownDetails"
    :cancel="() => cancel(runId)"
  >
    <template #default="{ running }">
      <div class="text-subtitle-2 text-medium-emphasis mb-2">{{ t('run.log') }}</div>
      <!-- a new run starts at the end of its own log -->
      <RunLog :key="runId" :lines="lines" :running="running" />
    </template>
  </RunFrame>
</template>
