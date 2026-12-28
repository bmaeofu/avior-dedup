<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import RunList from '../components/RunList.vue'
import type { RunHistoryEntry } from '../types'

const { t } = useI18n()

const text = (run: RunHistoryEntry, key: string) => String(run.params[key] ?? '')

const columns = computed(() => [
  { key: 'source', title: t('run.source'), value: (run: RunHistoryEntry) => text(run, 'source_dir') },
  { key: 'output', title: t('run.output'), value: (run: RunHistoryEntry) => text(run, 'output_file') },
])

function details(run: RunHistoryEntry) {
  const flags = run.params.flags
  return [{ label: t('run.flags'), value: Array.isArray(flags) ? flags.join(' ') : '' }]
}
</script>

<template>
  <RunList module="scraper" :columns="columns" :details="details" :clear-hint="t('run.clear.hintScraper')" />
</template>
