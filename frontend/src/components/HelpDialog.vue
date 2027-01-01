<script setup lang="ts">
import { onBeforeUnmount } from 'vue'
import { useI18n } from 'vue-i18n'
import { useHelp } from '../composables/useHelp'

const { t } = useI18n()
const { current, closeHelp } = useHelp()
onBeforeUnmount(closeHelp)
</script>

<template>
  <v-dialog
    :model-value="current !== null"
    max-width="560"
    aria-labelledby="help-dialog-title"
    @update:model-value="(open) => { if (!open) closeHelp() }"
  >
    <v-card v-if="current">
      <v-card-title class="d-flex align-center ga-2">
        <h2 id="help-dialog-title" class="text-h6">{{ t('common.helpFor', { option: current.title }) }}</h2>
        <v-spacer />
        <v-btn icon="mdi-close" variant="text" :aria-label="t('common.helpClose')" @click="closeHelp" />
      </v-card-title>
      <v-divider />
      <v-card-text class="help-text">{{ current.text }}</v-card-text>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.help-text {
  white-space: pre-line;
  line-height: 1.55;
}
</style>
