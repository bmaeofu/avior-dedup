<script setup lang="ts">
import { computed, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRunHistoryList } from '../composables/useRunHistoryList'
import type { HistoryModule } from '../lib/confirmRules'
import { runPath } from '../lib/modules'

/** Points to runs that still work. Dedup and Search & Move run side by side, the CLI modules one by one. */
const props = defineProps<{
  module: HistoryModule
  /** Look again when this changes, e.g. the error of a refused start. */
  recheck?: unknown
}>()

const { t } = useI18n()
const { runs, refresh } = useRunHistoryList(props.module)
watch(() => props.recheck, (value) => { if (value) refresh() })
const hint = computed(() => t(
  ['dedup', 'searchmove'].includes(props.module) ? 'form.stillRunningHint' : 'form.oneAtATime'))
const active = computed(() => runs.value.filter((run) => run.status === 'running'))
</script>

<template>
  <v-alert v-if="active.length > 0" type="info" variant="tonal" class="mb-4">
    <div v-for="run in active" :key="run.id">
      {{ t('form.stillRunning', { id: run.id }) }}
      <router-link :to="runPath(module, run.id)">{{ t('form.showRun') }}</router-link>
    </div>
    <div class="text-body-2 mt-1">{{ hint }}</div>
  </v-alert>
</template>
