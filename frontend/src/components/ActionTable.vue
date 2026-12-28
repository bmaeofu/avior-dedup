<script setup lang="ts">
import { computed } from 'vue'
import { useI18n } from 'vue-i18n'
import { useFormat } from '../composables/useFormat'

/** What was done with the files: count, share and, where known, size. */
const props = defineProps<{ counts: Record<string, number>; sizes?: Record<string, number> }>()

const { t, te } = useI18n()
const { number, percent, fileSize } = useFormat()

function look(action: string): { icon: string; color: string } {
  if (action.startsWith('KEEP')) return { icon: 'mdi-check-circle', color: 'success' }
  if (action.startsWith('DUPLICATE_WITH_ERRORS')) return { icon: 'mdi-alert-circle', color: 'error' }
  if (action.startsWith('DUPLICATE')) return { icon: 'mdi-content-copy', color: 'warning' }
  if (action.startsWith('error') || action === 'ERROR_MOVE') return { icon: 'mdi-alert-circle', color: 'error' }
  return ({
    NO_VIDEO: { icon: 'mdi-video-off', color: '' },
    SKIP_EXISTS: { icon: 'mdi-skip-next-circle', color: '' },
    moved: { icon: 'mdi-folder-move', color: 'success' },
    copied: { icon: 'mdi-content-copy', color: 'success' },
    deleted: { icon: 'mdi-delete', color: 'error' },
    'already exists': { icon: 'mdi-skip-next-circle', color: 'warning' },
    'test run': { icon: 'mdi-eye', color: 'info' },
  } as Record<string, { icon: string; color: string }>)[action] ?? { icon: 'mdi-help-circle', color: '' }
}

function name(action: string): string {
  const key = `action.${action.replace(/ /g, '_')}`
  if (te(key, 'de')) return t(key)
  if (action.startsWith('error: ')) return t('action.error', { reason: action.slice(7) })
  const words = action.replace(/_/g, ' ').toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

const sum = (values: Record<string, number>) => Object.values(values).reduce((a, b) => a + b, 0)
const total = computed(() => sum(props.counts))
const hasSizes = computed(() => Object.keys(props.sizes ?? {}).length > 0)
const rows = computed(() =>
  Object.entries(props.counts).sort(([a], [b]) => a.localeCompare(b)).map(([action, count]) => ({
    action, count, ...look(action), name: name(action), size: props.sizes?.[action] ?? 0,
  })))
</script>

<template>
  <v-table>
    <thead>
      <tr>
        <th>{{ t('action.title') }}</th>
        <th class="text-right">{{ t('action.count') }}</th>
        <th class="text-right">{{ t('action.share') }}</th>
        <th v-if="hasSizes" class="text-right">{{ t('action.size') }}</th>
      </tr>
    </thead>
    <tbody>
      <tr v-for="row in rows" :key="row.action">
        <td class="py-1">
          <v-icon :icon="row.icon" :color="row.color || undefined" size="small" class="mr-2" />{{ row.name }}
        </td>
        <td class="text-right">{{ number(row.count) }}</td>
        <td class="text-right text-no-wrap">{{ percent(total ? row.count / total : 0) }}</td>
        <td v-if="hasSizes" class="text-right text-no-wrap">{{ fileSize(row.size) }}</td>
      </tr>
      <tr class="font-weight-bold">
        <td>{{ t('action.total') }}</td>
        <td class="text-right">{{ number(total) }}</td>
        <td class="text-right text-no-wrap">{{ percent(1) }}</td>
        <td v-if="hasSizes" class="text-right text-no-wrap">{{ fileSize(sum(sizes ?? {})) }}</td>
      </tr>
    </tbody>
  </v-table>
</template>
