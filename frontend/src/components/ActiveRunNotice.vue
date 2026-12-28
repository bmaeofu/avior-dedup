<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRunHistoryList } from '../composables/useRunHistoryList'
import { runPath } from '../lib/modules'

/** Points to runs that still work; the server would run a second one beside them. */
const props = defineProps<{ module: 'dedup' | 'searchmove' }>()

const { t } = useI18n()
const { runs } = useRunHistoryList(props.module)
const active = computed(() => runs.value.filter((run) => run.status === 'running'))
</script>

<template>
  <v-alert v-if="active.length > 0" type="info" variant="tonal" class="mb-4">
    <div v-for="run in active" :key="run.id">
      {{ t('form.stillRunning', { id: run.id }) }}
      <router-link :to="runPath(module, run.id)">{{ t('form.showRun') }}</router-link>
    </div>
    <div class="text-body-2 mt-1">{{ t('form.stillRunningHint') }}</div>
  </v-alert>
</template>
