<script setup lang="ts">
import { computed, onUnmounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { useDisplay } from 'vuetify'
import { useConfirm } from '../composables/useConfirm'
import { useFormat } from '../composables/useFormat'
import { useModuleRuns } from '../composables/useModuleRuns'
import { useRunHistoryList } from '../composables/useRunHistoryList'
import type { HistoryModule } from '../lib/confirmRules'
import { MODULE_PATHS, runPath } from '../lib/modules'
import type { RunHistoryEntry } from '../types'
import RunStatus from './RunStatus.vue'

const props = defineProps<{
  module: HistoryModule
  columns: { key: string; title: string; value: (run: RunHistoryEntry) => string }[]
  /** Parameters shown when a row is expanded. */
  details: (run: RunHistoryEntry) => { label: string; value: string }[]
  /** Offer these modes when repeating instead of starting right away. */
  repeatModes?: { title: string; value: string }[]
  /** What else disappears when the history is cleared. */
  clearHint?: string
}>()

const { t } = useI18n()
const { smAndDown } = useDisplay()
const { dateTime } = useFormat()
const { confirm } = useConfirm()
const router = useRouter()
const { repeat } = useModuleRuns(props.module)
const { runs, loading, error, refresh, clear } = useRunHistoryList(props.module)

const expanded = ref<number[]>([])
const busyId = ref<number | null>(null)
const clearing = ref(false)
const actionError = ref<string | null>(null)

const hasFinishedRuns = computed(() => runs.value.some((run) => run.status !== 'running'))
const reasonOf = (e: unknown) => (e instanceof Error ? e.message : String(e))

// a repeat that is answered after the list was left must not navigate
let left = false
onUnmounted(() => { left = true })

function toggle(id: number) {
  expanded.value = expanded.value.includes(id)
    ? expanded.value.filter((entry) => entry !== id)
    : [...expanded.value, id]
}

function open(run: RunHistoryEntry) {
  void router.push(runPath(props.module, run.id))
}

async function onRepeat(run: RunHistoryEntry, mode?: string) {
  if (busyId.value !== null) return
  busyId.value = run.id
  actionError.value = null
  try {
    const runId = await repeat(run, mode)
    if (runId !== null && !left) await router.push(runPath(props.module, runId))
  } catch (e) {
    actionError.value = t('run.repeatFailed', { reason: reasonOf(e) })
  } finally {
    busyId.value = null
  }
}

async function onClear() {
  const agreed = await confirm({
    title: t('run.clear.title'),
    text: [t('run.clear.text'), props.clearHint].filter(Boolean).join(' '),
    confirmLabel: t('run.clear.label'),
    danger: true,
  })
  if (!agreed) return
  clearing.value = true
  actionError.value = null
  try {
    await clear()
  } catch (e) {
    actionError.value = t('run.clear.failed', { reason: reasonOf(e) })
  } finally {
    clearing.value = false
  }
}
</script>

<template>
  <v-card class="page-card">
    <div class="d-flex flex-wrap align-center ga-2 px-4 py-3">
      <h2 class="card-title mr-auto">{{ t('nav.runs') }}</h2>
      <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" :loading="loading" @click="refresh">
        {{ t('run.refresh') }}
      </v-btn>
      <v-btn
        size="small"
        variant="tonal"
        color="error"
        prepend-icon="mdi-delete-sweep"
        :disabled="!hasFinishedRuns"
        :loading="clearing"
        @click="onClear"
      >
        {{ t('run.clear.button') }}
      </v-btn>
    </div>
    <v-divider />

    <v-card-text>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">
        {{ t('run.listFailed', { reason: error }) }}
      </v-alert>
      <v-alert v-if="actionError" type="error" variant="tonal" class="mb-3">{{ actionError }}</v-alert>

      <div v-if="runs.length === 0" class="text-medium-emphasis">
        {{ loading ? t('run.loadingList') : error ? '' : t('run.empty') }}
        <div v-if="!loading && !error" class="mt-3">
          <v-btn variant="tonal" prepend-icon="mdi-plus" :to="MODULE_PATHS[module].page || '/'">{{ t('nav.newRun') }}</v-btn>
        </div>
      </div>

      <!-- one markup for both layouts: on a phone each row is shown as a card -->
      <v-table v-else :class="{ 'run-cards': smAndDown }">
        <thead v-if="!smAndDown">
          <tr>
            <th class="toggle-cell"><span class="d-sr-only">{{ t('run.parameters') }}</span></th>
            <th>{{ t('run.id') }}</th>
            <th>{{ t('run.statusLabel') }}</th>
            <th>{{ t('run.started') }}</th>
            <th v-for="column in columns" :key="column.key">{{ column.title }}</th>
            <th><span class="d-sr-only">{{ t('run.repeat') }}</span></th>
          </tr>
        </thead>
        <tbody>
          <template v-for="run in runs" :key="run.id">
            <tr class="run-row" @click="open(run)">
              <td class="toggle-cell">
                <v-btn
                  :icon="expanded.includes(run.id) ? 'mdi-chevron-down' : 'mdi-chevron-right'"
                  size="x-small"
                  variant="text"
                  :aria-expanded="expanded.includes(run.id)"
                  :aria-label="t(expanded.includes(run.id) ? 'run.hideParameters' : 'run.showParameters', { id: run.id })"
                  @click.stop="toggle(run.id)"
                />
              </td>
              <td>
                <router-link class="text-primary" :to="runPath(module, run.id)" @click.stop>#{{ run.id }}</router-link>
              </td>
              <td><RunStatus :status="run.status" /></td>
              <td class="text-no-wrap time-cell">{{ dateTime(run.created_at) }}</td>
              <td v-for="column in columns" :key="column.key" class="value-cell">
                <span v-if="smAndDown" class="text-medium-emphasis">{{ column.title }}: </span>{{ column.value(run) || '–' }}
              </td>
              <td class="text-right repeat-cell" @click.stop>
                <v-menu v-if="repeatModes" :disabled="run.status === 'running'">
                  <template #activator="{ props: menu }">
                    <v-btn
                      v-bind="menu"
                      icon="mdi-repeat"
                      size="small"
                      variant="text"
                      :aria-label="t('run.repeatOne', { id: run.id })"
                      :title="t('run.repeat')"
                      :loading="busyId === run.id"
                      :disabled="run.status === 'running'"
                    />
                  </template>
                  <v-list density="compact">
                    <v-list-item
                      v-for="mode in repeatModes"
                      :key="mode.value"
                      :title="mode.title"
                      @click="onRepeat(run, mode.value)"
                    />
                  </v-list>
                </v-menu>
                <v-btn
                  v-else-if="run.mode !== 'selection'"
                  icon="mdi-repeat"
                  size="small"
                  variant="text"
                  :aria-label="t('run.repeatOne', { id: run.id })"
                  :title="t('run.repeat')"
                  :loading="busyId === run.id"
                  :disabled="run.status === 'running'"
                  @click="onRepeat(run)"
                />
              </td>
            </tr>
            <tr v-if="expanded.includes(run.id)" class="detail-row">
              <td :colspan="columns.length + 5">
                <dl class="details">
                  <template v-for="detail in details(run)" :key="detail.label">
                    <dt class="text-medium-emphasis">{{ detail.label }}</dt>
                    <dd>{{ detail.value || '–' }}</dd>
                  </template>
                </dl>
              </td>
            </tr>
          </template>
        </tbody>
      </v-table>
    </v-card-text>
  </v-card>
</template>

<style scoped>
.run-row {
  cursor: pointer;
}
.toggle-cell {
  width: 40px;
}
.value-cell {
  word-break: break-word;
}
.details {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 16px;
  padding: 8px 0;
}
.details dd {
  white-space: pre-line;
  word-break: break-word;
}

.run-cards :deep(tr) {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 4px 12px;
  padding: 8px 0;
  border-bottom: thin solid rgba(var(--v-border-color), var(--v-border-opacity));
}
.run-cards :deep(td) {
  height: auto !important;
  padding: 0 !important;
  border: 0 !important;
}
.run-cards :deep(.time-cell),
.run-cards :deep(.value-cell),
.run-cards :deep(.detail-row td) {
  order: 1;
  flex-basis: 100%;
}
.run-cards :deep(.repeat-cell) {
  margin-left: auto;
}
</style>
