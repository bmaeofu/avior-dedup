<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import RunList from '../components/RunList.vue'
import { useJobRunFields } from '../composables/useJobRunFields'
import type { RunHistoryEntry } from '../types'

const { t } = useI18n()
const { modes, modeName, source, target, further, resultText } = useJobRunFields('searchmove')

const columns = computed(() => [
  { key: 'mode', title: t('run.mode'), value: (run: RunHistoryEntry) => modeName(run.mode) },
  { key: 'source', title: t('run.source'), value: source },
  { key: 'result', title: t('run.result'), value: resultText },
])
const details = (run: RunHistoryEntry) => [{ label: t('run.target'), value: target(run) }, ...further(run)]
</script>

<template>
  <RunList module="searchmove" :columns="columns" :details="details" :repeat-modes="modes" />
</template>
