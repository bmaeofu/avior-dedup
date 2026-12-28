<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps<{ status: string }>()
const { t } = useI18n()

const LOOK: Record<string, { key: string; color: string; icon: string }> = {
  running: { key: 'run.status.running', color: 'info', icon: 'mdi-progress-clock' },
  completed: { key: 'run.status.completed', color: 'success', icon: 'mdi-check' },
  failed: { key: 'run.status.failed', color: 'error', icon: 'mdi-alert-circle' },
  cancelled: { key: 'run.status.cancelled', color: 'warning', icon: 'mdi-cancel' },
}
const look = computed(() => LOOK[props.status])
</script>

<template>
  <v-chip
    size="small"
    variant="tonal"
    :color="look?.color"
    :prepend-icon="look?.icon ?? 'mdi-help-circle'"
  >
    {{ look ? t(look.key) : status }}
  </v-chip>
</template>
