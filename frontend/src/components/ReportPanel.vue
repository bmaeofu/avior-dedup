<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import type { MoveTranscodedReport } from '../types'
import LoadState from './LoadState.vue'

/** Summary and report the last run of a kind left on the server. */
const props = defineProps<{ fetchReport: () => Promise<MoveTranscodedReport> }>()

const { t } = useI18n()
const report = ref<MoveTranscodedReport | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)

async function load() {
  loading.value = true
  error.value = null
  try {
    report.value = await props.fetchReport()
  } catch (e) {
    error.value = t('common.loadFailed', { reason: e instanceof Error ? e.message : String(e) })
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<template>
  <div class="mt-4">
    <div class="d-flex align-center ga-1">
      <h4>{{ t('transcoded.report.title') }}</h4>
      <v-btn
        icon="mdi-refresh"
        size="x-small"
        variant="text"
        :loading="loading"
        :aria-label="t('transcoded.report.reload')"
        @click="load"
      />
    </div>
    <LoadState :loading="loading" :loaded="false" :error="error" @retry="load" />
    <template v-if="report">
      <p v-if="!report.summary.trim() && !report.report.trim()" class="text-body-2 text-medium-emphasis">
        {{ t('transcoded.report.none') }}
      </p>
      <pre v-if="report.summary.trim()" class="summary" tabindex="0">{{ report.summary.trim() }}</pre>
      <v-expansion-panels v-if="report.report.trim()" variant="accordion">
        <v-expansion-panel :title="t('transcoded.report.full')" elevation="0">
          <template #text>
            <pre class="report" tabindex="0">{{ report.report }}</pre>
          </template>
        </v-expansion-panel>
      </v-expansion-panels>
    </template>
  </div>
</template>

<style scoped>
h4 {
  font-size: 0.875rem;
  font-weight: 500;
  color: rgba(var(--v-theme-on-surface), var(--v-medium-emphasis-opacity));
}
pre {
  max-height: 50vh;
  margin: 0;
  overflow: auto;
  font-size: 0.8rem;
}
.report {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
/* a table in columns; it scrolls instead of breaking */
.summary {
  max-height: 30vh;
}
</style>
