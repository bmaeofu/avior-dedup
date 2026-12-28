<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useFormat } from '../composables/useFormat'
import type { ProgressSnapshot } from '../types'

/** Phase, progress bar and counters of a run in the server process. */
const props = defineProps<{
  module: 'dedup' | 'searchmove'
  progress: ProgressSnapshot | null
  /** Off for an ended run: only the counters say how far it came. */
  running: boolean
}>()

const { t } = useI18n()
const { number } = useFormat()

// start and width of each phase on the bar, in percent
const PHASES: Record<string, Record<string, { key: string; from: number; width: number }>> = {
  dedup: {
    scanning: { key: 'progress.scanning', from: 0, width: 50 },
    planning: { key: 'progress.planning', from: 50, width: 25 },
    executing: { key: 'progress.executing', from: 75, width: 25 },
  },
  searchmove: {
    scanning: { key: 'progress.scanning', from: 0, width: 10 },
    searching: { key: 'progress.searching', from: 10, width: 60 },
    executing: { key: 'progress.executing', from: 70, width: 30 },
  },
}
const phase = computed(() => PHASES[props.module][props.progress?.phase ?? ''])

/** Done and total within the phase; null when the total is not known. */
const step = computed<[number, number] | null>(() => {
  const p = props.progress
  if (!p) return null
  const steps: Record<string, [number, number]> = {
    scanning: [p.dirs_completed, p.dirs_total],
    planning: [p.files_planned, p.total_files_to_move],
    // the searching phase reports its number of files in dirs_total
    searching: [p.files_scanned, p.dirs_total],
    executing: [p.files_moved, p.total_files_to_move],
  }
  const found = steps[p.phase]
  return found && found[1] > 0 ? found : null
})

const percent = computed(() => {
  if (!phase.value) return undefined
  if (!step.value) return props.progress?.phase === 'scanning' ? undefined : phase.value.from
  return Math.round(phase.value.from + Math.min(step.value[0] / step.value[1], 1) * phase.value.width)
})

const counters = computed(() => {
  const p = props.progress
  if (!p) return []
  return [
    { label: t('progress.scanned'), value: number(p.files_scanned) },
    { label: t(`progress.found.${props.module}`), value: number(p.groups_found) },
    ...(p.phase === 'planning'
      ? [{ label: t('progress.planned'), value: `${number(p.files_planned)} / ${number(p.total_files_to_move)}` }]
      : []),
    ...(p.phase === 'planning' && p.probe_total > 0
      ? [{ label: t('progress.probed'), value: `${number(p.probe_done)} / ${number(p.probe_total)}` }]
      : []),
    { label: t('progress.handled'), value: p.phase === 'planning' && props.running
      ? number(0) : `${number(p.files_moved)} / ${number(p.total_files_to_move)}` },
  ]
})
const place = computed(() => props.progress?.current_file || props.progress?.current_dir || '')
</script>

<template>
  <div>
    <template v-if="running">
      <div class="text-body-1 mb-2">
        {{ t(phase?.key ?? 'progress.starting') }}
        <span v-if="module === 'dedup' && progress?.phase === 'scanning' && step" class="text-medium-emphasis">
          {{ t('progress.dirs', { done: number(step[0]), total: number(step[1]) }) }}
        </span>
      </div>
      <v-progress-linear
        :model-value="percent"
        :indeterminate="percent === undefined"
        :aria-label="t(phase?.key ?? 'progress.starting')"
        color="primary"
        height="8"
        rounded
        class="mb-4"
      />
    </template>
    <div v-else class="text-body-1 mb-2">{{ t('progress.reached') }}</div>

    <div class="d-flex flex-wrap ga-6">
      <div v-for="counter in counters" :key="counter.label">
        <div class="text-body-2 text-medium-emphasis">{{ counter.label }}</div>
        <div class="text-h6">{{ counter.value }}</div>
      </div>
    </div>
    <div v-if="running && place" class="text-body-2 text-medium-emphasis mt-3 place">{{ place }}</div>
  </div>
</template>

<style scoped>
/* two lines are kept free so the page does not jump with every path */
.place {
  min-height: 2.9em;
  word-break: break-all;
}
</style>
