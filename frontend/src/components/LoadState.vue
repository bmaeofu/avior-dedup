<script setup lang="ts">
import { useI18n } from 'vue-i18n'

/** Progress and errors of stored content, with a retry while nothing could be read. */
defineProps<{ loading: boolean; loaded: boolean; error: string | null }>()
defineEmits<{ retry: [] }>()

const { t } = useI18n()
</script>

<template>
  <v-progress-linear v-if="loading" indeterminate color="primary" class="mb-3" />
  <v-alert v-if="error" type="error" variant="tonal" class="mb-3">
    {{ error }}
    <template v-if="!loaded" #append>
      <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" @click="$emit('retry')">
        {{ t('common.reload') }}
      </v-btn>
    </template>
  </v-alert>
</template>
