<script setup lang="ts">
import { onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'

const props = defineProps<{ lines: string[]; running: boolean }>()
const { t } = useI18n()

// "at the end" with some tolerance for fractional scroll positions
const END_TOLERANCE_PX = 24

const element = ref<HTMLElement | null>(null)
const atEnd = ref(true)

function onScroll() {
  const log = element.value
  if (log) atEnd.value = log.scrollHeight - log.scrollTop - log.clientHeight <= END_TOLERANCE_PX
}

function scrollToEnd() {
  if (element.value) element.value.scrollTop = element.value.scrollHeight
  atEnd.value = true
}

// follow the output only for a reader who is at the end
watch(() => props.lines.length, () => {
  if (atEnd.value) scrollToEnd()
}, { flush: 'post' })
onMounted(scrollToEnd)
</script>

<template>
  <v-sheet border class="run-log">
    <pre ref="element" tabindex="0" @scroll="onScroll">{{
      lines.length > 0 ? lines.join('\n') : running ? t('run.noOutputYet') : t('run.noOutput')
    }}</pre>
    <v-btn
      v-if="!atEnd"
      class="to-end"
      size="small"
      color="primary"
      prepend-icon="mdi-arrow-down"
      @click="scrollToEnd"
    >
      {{ t('run.toEnd') }}
    </v-btn>
  </v-sheet>
</template>

<style scoped>
.run-log {
  position: relative;
}
.run-log pre {
  max-height: 60vh;
  overflow: auto;
  white-space: pre-wrap;
  word-break: break-word;
  font-size: 0.8rem;
  margin: 0;
  padding: 12px;
}
.to-end {
  position: absolute;
  right: 24px;
  bottom: 12px;
}
</style>
