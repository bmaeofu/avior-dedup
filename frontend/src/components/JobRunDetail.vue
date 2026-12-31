<script setup lang="ts">
import { computed, toRef } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDisplay } from 'vuetify'
import { useJobRun } from '../composables/useJobRun'
import { useJobRunFields } from '../composables/useJobRunFields'
import type { SearchMoveMatchEntry } from '../types'
import ActionTable from './ActionTable.vue'
import RunFrame from './RunFrame.vue'
import RunProgress from './RunProgress.vue'

/** Page of a dedup or Search & Move run. */
const props = defineProps<{ module: 'dedup' | 'searchmove'; runId: number }>()

const { t } = useI18n()
const { xs } = useDisplay()
const { run, progress, result, loadingResult, error, notFound, reconnecting, cancel } =
  useJobRun<{ matches?: SearchMoveMatchEntry[] } & Record<string, unknown>>(props.module, toRef(props, 'runId'))
const { modes, primary, further, resultText } = useJobRunFields(props.module)

const details = computed(() => (run.value ? primary(run.value) : []))
const parameters = computed(() => (run.value ? further(run.value) : []))

/** Outcome from the running server or, later, from the history. */
const outcome = computed(() => {
  const source = result.value ?? run.value?.summary
  if (run.value?.status !== 'completed' || !source) return null
  return {
    text: resultText({ ...run.value, summary: source }),
    counts: (source.action_counts ?? {}) as Record<string, number>,
    sizes: source.action_sizes as Record<string, number> | undefined,
    logPath: typeof source.log_path === 'string' ? source.log_path : '',
    matched: Number(source.files_matched ?? 0),
  }
})
const onlyLooked = computed(() => run.value?.mode === 'f' || run.value?.mode === 'test')

const headers = computed(() => [
  { title: t('searchmove.match.file'), key: 'file_path' },
  { title: t('searchmove.match.expression'), key: 'matched_expression' },
  { title: t('searchmove.match.found'), key: 'found_values' },
])
</script>

<template>
  <RunFrame
    :module="module"
    :run-id="runId"
    :run="run"
    :error="error"
    :not-found="notFound"
    :reconnecting="reconnecting"
    :details="details"
    :cancel="cancel"
    :repeat-modes="modes"
  >
    <template #default="{ running }">
      <RunProgress
        v-if="running || (!outcome && progress && (progress.files_scanned > 0 || progress.files_moved > 0))"
        :module="module"
        :progress="progress"
        :running="running"
      />

      <template v-if="outcome">
        <h3 class="card-title mb-1">{{ outcome.text }}</h3>
        <div v-if="onlyLooked" class="text-body-2 text-medium-emphasis mb-3">{{ t(`${module}.onlyLooked`) }}</div>
        <ActionTable
          v-if="Object.keys(outcome.counts).length > 0"
          :counts="outcome.counts"
          :sizes="outcome.sizes"
          class="mb-4"
        />

        <template v-if="module === 'searchmove' && outcome.matched > 0">
          <h3>{{ t('searchmove.match.title') }}</h3>
          <v-data-table
            v-if="result?.matches?.length"
            :headers="headers"
            :items="result.matches"
            :items-per-page="25"
            :mobile="xs"
            density="compact"
            class="matches mb-4"
          />
          <v-progress-linear v-else-if="loadingResult" indeterminate color="primary" class="mb-4" />
          <p v-else class="text-body-2 mb-4">{{ t('searchmove.match.onlyInLog') }}</p>
        </template>

        <p v-if="outcome.logPath" class="text-body-2">
          <span class="text-medium-emphasis">{{ t('run.logFile') }}</span>
          <code class="log-path">{{ outcome.logPath }}</code>
        </p>
      </template>

      <v-expansion-panels v-if="parameters.length > 0" class="mt-4" variant="accordion">
        <v-expansion-panel :title="t('run.allParameters')" elevation="0">
          <template #text>
            <dl class="parameters">
              <template v-for="entry in parameters" :key="entry.label">
                <dt class="text-medium-emphasis">{{ entry.label }}</dt>
                <dd>{{ entry.value }}</dd>
              </template>
            </dl>
          </template>
        </v-expansion-panel>
      </v-expansion-panels>
    </template>
  </RunFrame>
</template>

<style scoped>
.matches :deep(td) {
  word-break: break-all;
}
.log-path {
  margin-left: 8px;
  word-break: break-all;
}
/* the title lines up with the text above it */
:deep(.v-expansion-panel-title),
:deep(.v-expansion-panel-text__wrapper) {
  padding-inline: 0;
}
.parameters {
  display: grid;
  grid-template-columns: minmax(120px, auto) 1fr;
  gap: 4px 16px;
}
.parameters dd {
  word-break: break-word;
}
</style>
