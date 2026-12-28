<script setup lang="ts">
import { useI18n } from 'vue-i18n'

defineProps<{
  dirty: boolean
  /** Nothing may be saved before the current content was read. */
  loaded: boolean
  saving?: boolean
  saved?: boolean
}>()
defineEmits<{ save: []; discard: [] }>()

const { t } = useI18n()
</script>

<template>
  <div class="d-flex align-center flex-wrap ga-3 mt-4">
    <slot />
    <v-spacer />
    <v-fade-transition>
      <span v-if="saved && !dirty" role="status" class="text-success text-body-2">
        <v-icon start size="small">mdi-check</v-icon>{{ t('common.saved') }}
      </span>
    </v-fade-transition>
    <v-btn variant="tonal" :disabled="!dirty || saving" @click="$emit('discard')">
      {{ t('common.discard') }}
    </v-btn>
    <v-btn
      color="primary"
      prepend-icon="mdi-content-save"
      :loading="saving"
      :disabled="!loaded || !dirty"
      @click="$emit('save')"
    >
      {{ t('common.save') }}
    </v-btn>
  </div>
</template>
