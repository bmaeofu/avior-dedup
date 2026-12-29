<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ActiveRunNotice from '../components/ActiveRunNotice.vue'
import AuditSection from '../components/AuditSection.vue'
import LoadState from '../components/LoadState.vue'
import PageCard from '../components/PageCard.vue'
import { useConfirm } from '../composables/useConfirm'
import { useFormat } from '../composables/useFormat'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import { useRunStart } from '../composables/useRunStart'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import { ApiError } from '../lib/api'
import { isChanged, sectionApproval } from '../lib/approvals'
import type { ReclassifyErrorLog, ReclassifyReport, ReclassifyRow } from '../types'

const { t, locale } = useI18n()
const { dateTime } = useFormat()
const { confirm } = useConfirm()
const {
  clearAuditCache,
  loadReclassifyReport, saveReclassifyApproval, loadReclassifyErrorLogs, loadReclassifyErrorLog, loadReclassifyUndo,
} = useMoveTranscoded()
const { starting, error: startError, submit } = useRunStart('move_transcoded')
const reasonOf = (e: unknown) => (e instanceof Error ? e.message : String(e))

// --- report and approvals ---

const report = ref<ReclassifyReport | null>(null)
const rows = computed(() => report.value?.rows ?? [])
/** The approvals belong to an older report. */
const stale = ref(false)
const noReport = ref(false)
const loading = ref(false)
const loadError = ref<string | null>(null)
const selected = ref<Set<string>>(new Set())
/** What the server has stored; only this is moved. */
const saved = ref<Set<string>>(new Set())
const dirty = computed(() => isChanged(rows.value, selected.value, saved.value))
useUnsavedChanges(dirty)

async function loadReport() {
  loading.value = true
  loadError.value = null
  noReport.value = false
  try {
    const data = await loadReclassifyReport()
    const stored = new Set(data.approval.rows.map((row) => row.id))
    if (dirty.value) {
      // keep what was changed here; rows that are new follow the server
      const known = new Set(rows.value.map((row) => row.id))
      selected.value = new Set(data.report.rows.map((row) => row.id)
        .filter((id) => (known.has(id) ? selected.value : stored).has(id)))
    } else {
      selected.value = new Set(data.report.rows.map((row) => row.id).filter((id) => stored.has(id)))
    }
    saved.value = stored
    report.value = data.report
    stale.value = data.stale
  } catch (e) {
    if (e instanceof ApiError && e.status === 404) {
      noReport.value = true
      report.value = null
    } else {
      loadError.value = t('common.loadFailed', { reason: reasonOf(e) })
    }
  } finally {
    loading.value = false
  }
}

function select(ids: string[], on: boolean) {
  const next = new Set(selected.value)
  for (const id of ids) {
    if (on) next.add(id)
    else next.delete(id)
  }
  selected.value = next
}

const saving = ref(false)
const actionError = ref<string | null>(null)
const message = ref<string | null>(null)
async function save(section = rows.value) {
  if (saving.value) return
  saving.value = true
  actionError.value = null
  message.value = null
  try {
    const ids = sectionApproval(rows.value, section, selected.value, saved.value)
    await saveReclassifyApproval(ids)
    message.value = t('transcoded.audit.saved', ids.length)
    saved.value = new Set(ids)
    await loadReport()
  } catch (e) {
    actionError.value = t('common.saveFailed', { reason: reasonOf(e) })
  } finally {
    saving.value = false
  }
}

const savedCount = computed(() => rows.value.filter((row) => saved.value.has(row.id)).length)
/** Why the moves cannot start; the server moves what is saved, not what is ticked. */
const locked = computed(() => {
  if (!report.value || loadError.value) return t('transcoded.audit.locked.report')
  if (stale.value) return t('transcoded.audit.locked.stale')
  if (dirty.value) return t('transcoded.audit.locked.unsaved')
  return savedCount.value === 0 ? t('transcoded.audit.locked.nothing') : ''
})

/** Approvals may have been saved elsewhere since; only what is shown here may start. */
async function move() {
  message.value = null
  const shown = [...saved.value].sort().join()
  await loadReport()
  if (locked.value) return
  if ([...saved.value].sort().join() !== shown) {
    message.value = t('transcoded.audit.changed')
    return
  }
  await submit({ kind: 'reclassify_apply' }, 'reclassify_apply', { approvals: savedCount.value })
}

// --- filter and sections ---

const search = ref('')
const currentFilter = ref<string | null>(null)
const targetFilter = ref<string | null>(null)
const valuesOf = (key: 'current_root' | 'proposed_target') =>
  [...new Set(rows.value.map((row) => row[key]).filter(Boolean))].sort((a, b) => a.localeCompare(b, locale.value))
const filtered = computed(() => {
  const term = (search.value ?? '').trim().toLocaleLowerCase()
  return rows.value.filter((row) =>
    (!currentFilter.value || row.current_root === currentFilter.value)
    && (!targetFilter.value || row.proposed_target === targetFilter.value)
    && (!term || [row.directory, row.source_path, row.reason, row.evidence]
      .some((value) => (value ?? '').toLocaleLowerCase().includes(term))))
})
const sectionOf = (row: ReclassifyRow) =>
  (row.category === 'mixed' || row.category === 'review' ? row.category : 'corrections')
const sections = computed(() => (['corrections', 'mixed', 'review'] as const).map((key) => {
  const all = rows.value.filter((row) => sectionOf(row) === key)
  return {
    key,
    rows: all,
    visible: filtered.value.filter((row) => sectionOf(row) === key),
    changed: isChanged(all, selected.value, saved.value),
  }
}))

// --- error logs and undo ---

const undoFiles = ref<string[]>([])
const errorLogs = ref<ReclassifyErrorLog[]>([])
const openLog = ref<{ name: string; content: string } | null>(null)
const filesError = ref<string | null>(null)
// undo works on the file of the last moves; numbered ones are archives
const canUndo = computed(() => undoFiles.value.some((path) => /(^|[\\/])reclassify_undo\.txt$/.test(path)))

async function loadFiles() {
  filesError.value = null
  const results = await Promise.allSettled([
    loadReclassifyUndo().then((files) => { undoFiles.value = files }),
    loadReclassifyErrorLogs().then((logs) => { errorLogs.value = logs }),
  ])
  const failed = results.find((result) => result.status === 'rejected')
  if (failed) filesError.value = t('common.loadFailed', { reason: reasonOf(failed.reason) })
}
async function showLog(entry: ReclassifyErrorLog) {
  filesError.value = null
  try {
    openLog.value = { name: entry.name, content: await loadReclassifyErrorLog(entry.name) }
  } catch (e) {
    filesError.value = t('common.loadFailed', { reason: reasonOf(e) })
  }
}

function reload() {
  message.value = null
  void loadReport()
  void loadFiles()
}
onMounted(reload)
const clearing = ref(false)
const busy = computed(() => starting.value || saving.value || clearing.value)

async function clearCache() {
  if (busy.value) return
  const agreed = await confirm({
    title: t('transcoded.audit.cacheTitle'),
    text: t('transcoded.audit.cacheText'),
    confirmLabel: t('transcoded.audit.clearCache'),
    danger: true,
  })
  if (!agreed || busy.value) return
  clearing.value = true
  startError.value = null
  actionError.value = null
  message.value = null
  try {
    const count = await clearAuditCache()
    message.value = count ? t('transcoded.audit.cacheCleared') : t('transcoded.audit.cacheEmpty')
  } catch (e) {
    actionError.value = e instanceof ApiError && e.status === 409
      ? t('transcoded.audit.cacheBusy')
      : t('transcoded.audit.cacheFailed')
  } finally {
    clearing.value = false
  }
}
</script>

<template>
  <div>
    <ActiveRunNotice module="move_transcoded" :recheck="startError" />
    <PageCard :title="t('nav.audit')" :subtitle="t('transcoded.audit.subtitle')" :error="startError ?? actionError" :message="message">
      <template #actions>
        <v-btn size="small" variant="text" prepend-icon="mdi-delete-outline" :loading="clearing" :disabled="busy" @click="clearCache">
          {{ t('transcoded.audit.clearCache') }}
        </v-btn>
        <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" :loading="loading" @click="reload">
          {{ t('transcoded.audit.reload') }}
        </v-btn>
      </template>

      <ol class="steps">
        <li>
          <p>{{ t('transcoded.audit.step.audit') }}</p>
          <v-btn
            :color="report ? undefined : 'primary'"
            :variant="report ? 'tonal' : 'flat'"
            prepend-icon="mdi-magnify"
            :disabled="busy"
            @click="submit({ kind: 'reclassify_audit' }, 'reclassify_audit')"
          >
            {{ t('transcoded.audit.start') }}
          </v-btn>
        </li>
        <li>
          <p>{{ t('transcoded.audit.step.approve') }}</p>
          <v-btn
            color="primary"
            prepend-icon="mdi-content-save"
            :loading="saving"
            :disabled="busy || !report || !(dirty || stale)"
            @click="save()"
          >
            {{ t('transcoded.audit.saveAll', { n: selected.size }) }}
          </v-btn>
        </li>
        <li>
          <p>{{ t('transcoded.audit.step.move') }}</p>
          <v-btn
            color="warning"
            prepend-icon="mdi-folder-move"
            :disabled="busy || loading || !!locked"
            @click="move"
          >
            {{ t('transcoded.audit.move', { n: savedCount }) }}
          </v-btn>
          <p v-if="locked" class="text-body-2 text-medium-emphasis mt-1 mb-0">{{ locked }}</p>
        </li>
      </ol>

      <LoadState :loading="loading" :loaded="false" :error="loadError" @retry="loadReport" />
      <v-alert v-if="noReport" type="info" variant="tonal" class="mb-4">{{ t('transcoded.audit.none') }}</v-alert>

      <template v-if="report">
        <p class="text-body-2 text-medium-emphasis mb-3">
          {{ t('transcoded.audit.generated', { date: dateTime(report.generated), n: filtered.length, total: rows.length }) }}
        </p>
        <v-row dense class="mb-4">
          <v-col cols="12" md="4">
            <v-text-field v-model="search" :label="t('transcoded.audit.search')" clearable hide-details />
          </v-col>
          <v-col cols="12" sm="6" md="4">
            <v-select
              v-model="currentFilter"
              :items="valuesOf('current_root')"
              :label="t('transcoded.audit.column.current')"
              clearable
              hide-details
            />
          </v-col>
          <v-col cols="12" sm="6" md="4">
            <v-select
              v-model="targetFilter"
              :items="valuesOf('proposed_target')"
              :label="t('transcoded.audit.column.target')"
              clearable
              hide-details
            />
          </v-col>
        </v-row>
        <AuditSection
          v-for="section in sections"
          :key="section.key"
          :title="t(`transcoded.audit.section.${section.key}`)"
          :rows="section.rows"
          :visible="section.visible"
          :selected="selected"
          :changed="section.changed"
          :busy="busy"
          @select="select"
          @save="save(section.rows)"
        />
      </template>

      <v-divider class="my-4" />
      <h3>{{ t('transcoded.audit.after') }}</h3>
      <v-alert v-if="filesError" type="error" variant="tonal" class="mb-3">{{ filesError }}</v-alert>
      <p class="text-body-2">{{ t(canUndo ? 'transcoded.audit.undoText' : 'transcoded.audit.undoNone') }}</p>
      <p v-for="file in undoFiles" :key="file" class="text-body-2 text-medium-emphasis path">{{ file }}</p>
      <v-btn
        color="warning"
        prepend-icon="mdi-undo"
        class="mt-2 mb-6"
        :disabled="busy || !canUndo"
        @click="submit({ kind: 'reclassify_undo' }, 'reclassify_undo')"
      >
        {{ t('transcoded.undo.start') }}
      </v-btn>

      <h3>{{ t('transcoded.audit.errorLogs') }}</h3>
      <p v-if="!errorLogs.length" class="text-body-2 text-medium-emphasis">{{ t('transcoded.audit.noErrorLogs') }}</p>
      <div v-for="entry in errorLogs" :key="entry.name" class="d-flex flex-wrap align-center ga-2 mb-2">
        <span class="mr-2">
          {{ t('run.title', { id: entry.run_id }) }}, {{ dateTime(entry.datetime) }}:
          {{ t('transcoded.audit.failed', entry.retries) }}
        </span>
        <v-btn size="small" variant="tonal" @click="showLog(entry)">{{ t('transcoded.audit.show') }}</v-btn>
        <v-btn
          v-if="entry.retries"
          size="small"
          color="warning"
          :disabled="busy"
          @click="submit({ kind: 'reclassify_retry', retry_run: entry.run_id }, 'reclassify_retry')"
        >
          {{ t('transcoded.audit.retry') }}
        </v-btn>
      </div>
      <v-sheet v-if="openLog" border class="mt-3">
        <div class="text-body-2 text-medium-emphasis px-3 pt-2">{{ openLog.name }}</div>
        <pre class="error-log" tabindex="0">{{ openLog.content }}</pre>
      </v-sheet>
    </PageCard>
  </div>
</template>

<style scoped>
.steps {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 16px 32px;
  margin-bottom: 24px;
  padding-left: 20px;
}
.steps p {
  margin-bottom: 8px;
}
h3 {
  margin-bottom: 8px;
  font-size: 1rem;
  font-weight: 500;
}
.path {
  margin-bottom: 4px;
  overflow-wrap: anywhere;
}
.error-log {
  max-height: 320px;
  overflow: auto;
  margin: 0;
  padding: 12px;
  font-size: 0.8rem;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
</style>
