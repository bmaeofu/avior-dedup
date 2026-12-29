<script setup lang="ts">
import { ref, shallowRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { readJson } from '../lib/api'

interface Budget {
  role: 'primary' | 'fallback' | 'chat' | 'paid' | 'ollama' | 'ollama_fallback'
  model: string
  api: string
  key_index: number
  cooldown_seconds: number
  rpm: number | null
  tpm: number | null
  rpd: number | null
  requests_minute: number
  tokens_minute: number
  requests_day: number
}

const metrics = [
  ['rpm', 'requests_minute'],
  ['tpm', 'tokens_minute'],
  ['rpd', 'requests_day'],
] as const
const { t, n } = useI18n()
const open = ref(false)
const retry = ref(0)
const rows = shallowRef<Budget[]>([])
const loading = ref(false)
const failed = ref(false)

watch([open, retry], ([visible], [wasVisible], onCleanup) => {
  if (!visible) return
  if (!wasVisible) {
    rows.value = []
    failed.value = false
  }
  const controller = new AbortController()
  const { signal } = controller
  let timer: ReturnType<typeof setTimeout>
  onCleanup(() => {
    controller.abort()
    clearTimeout(timer)
  })

  async function refresh() {
    loading.value = true
    try {
      const response = await fetch('/api/llm/budgets', { signal })
      const data = await readJson<{ budgets: Budget[]; errors: string[] }>(response)
      if (signal.aborted) return
      rows.value = data.budgets
      failed.value = data.errors.length > 0
    } catch {
      if (signal.aborted) return
      rows.value = []
      failed.value = true
    }
    loading.value = false
    timer = setTimeout(refresh, 5000)
  }
  void refresh()
})
</script>

<template>
  <v-dialog v-model="open" max-width="680" scrollable aria-labelledby="llm-budgets-title">
    <template #activator="{ props }">
      <v-btn
        v-bind="props" icon="mdi-gauge" :title="t('budgets.title')"
        :aria-label="t('budgets.title')"
      />
    </template>
    <v-card>
      <v-card-title class="d-flex align-center">
        <h2 id="llm-budgets-title" class="text-h6">{{ t('budgets.title') }}</h2>
        <v-spacer />
        <v-btn icon="mdi-close" variant="text" :aria-label="t('budgets.close')" @click="open = false" />
      </v-card-title>
      <v-divider />
      <v-card-text class="px-4 px-sm-6">
        <p class="text-body-2 mb-4">{{ t('budgets.note') }}</p>
        <v-alert v-if="failed" type="warning" variant="tonal" class="mb-3">
          {{ t(rows.length ? 'budgets.partial' : 'budgets.failed') }}
          <v-btn variant="text" :loading="loading" :aria-label="t('common.reload')" @click="retry++">
            {{ t('common.reload') }}
          </v-btn>
        </v-alert>
        <p v-else-if="!rows.length" role="status">
          {{ t(loading ? 'budgets.loading' : 'budgets.empty') }}
        </p>
        <p v-if="rows.length" class="text-body-2 font-weight-medium mb-1">{{ t('budgets.legend') }}</p>
        <section v-for="row in rows" :key="`${row.role}:${row.model}:${row.key_index}`" class="budget py-3">
          <div class="d-flex flex-wrap align-center justify-space-between ga-1">
            <h3 class="text-subtitle-1 font-weight-bold">{{ row.model }}</h3>
            <span v-if="row.cooldown_seconds > 0" class="text-body-2 font-weight-medium">
              <v-icon icon="mdi-timer-sand" size="small" />
              {{ t('budgets.cooldown', { seconds: n(Math.ceil(row.cooldown_seconds)) }) }}
            </span>
          </div>
          <p class="text-body-2 text-medium-emphasis">
            {{ t(`budgets.roles.${row.role}`) }} · {{ row.api }} · {{ t('budgets.key', { index: row.key_index }) }}
          </p>
          <dl class="metrics mt-3">
            <div v-for="[limit, used] in metrics" :key="limit" class="metric">
              <dt class="text-caption">
                <abbr :title="t(`budgets.${limit}`)">{{ limit.toUpperCase() }}</abbr>
              </dt>
              <dd v-if="row[limit] === null" class="text-body-2">{{ t('budgets.unlimited') }}</dd>
              <dd v-else class="text-body-2">
                <strong>{{ n(Math.max(0, row[limit] - row[used])) }}</strong> / {{ n(row[limit]) }}
                <v-progress-linear
                  aria-hidden="true" rounded class="mt-1" :max="row[limit]"
                  :model-value="Math.max(0, row[limit] - row[used])" color="primary"
                />
              </dd>
            </div>
          </dl>
        </section>
      </v-card-text>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.budget {
  border-top: thin solid rgba(var(--v-border-color), var(--v-border-opacity));
  overflow-wrap: anywhere;
  font-variant-numeric: tabular-nums;
}
.metrics {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 16px;
}
@media (max-width: 599px) {
  .metrics { grid-template-columns: 1fr; gap: 10px; }
  .metric { display: grid; grid-template-columns: 3rem 1fr; }
  dd { text-align: end; }
}
</style>
