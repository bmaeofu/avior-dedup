<script setup lang="ts">
import { useI18n } from 'vue-i18n'
import { useHelp } from '../composables/useHelp'

const props = defineProps<{ title: string; help: string }>()
const { t } = useI18n()
const { openHelp } = useHelp()
</script>

<template>
  <v-btn
    class="help-button"
    icon="mdi-information-outline"
    size="x-small"
    variant="text"
    density="compact"
    :aria-label="t('common.helpFor', { option: props.title })"
    :title="t('common.helpFor', { option: props.title })"
    @click.stop.prevent="openHelp(props.title, props.help)"
  />
</template>

<style scoped>
.help-button {
  flex: 0 0 auto;
  opacity: 0.75;
}
.help-button:hover,
.help-button:focus-visible {
  opacity: 1;
}
</style>
