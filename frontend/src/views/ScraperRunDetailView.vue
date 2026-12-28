<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import RunDetail from '../components/RunDetail.vue'
import type { RunHistoryEntry } from '../types'

const route = useRoute()
const { t } = useI18n()
const runId = computed(() => Number(route.params.id))

function details(run: RunHistoryEntry) {
  const { source_dir, output_file, flags } = run.params
  return [
    { label: t('run.source'), value: String(source_dir ?? '') },
    { label: t('run.output'), value: String(output_file ?? '') },
    { label: t('run.flags'), value: Array.isArray(flags) ? flags.join(' ') : '' },
  ]
}
</script>

<template>
  <RunDetail module="scraper" :run-id="runId" :details="details" />
</template>
