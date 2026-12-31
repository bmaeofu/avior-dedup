<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { useConfirm, type ConfirmOptions } from '../composables/useConfirm'

const { current, settle } = useConfirm()
const route = useRoute()
const { t } = useI18n()

// keeps the content in place while the dialog fades out
const shown = ref<ConfirmOptions | null>(null)
// the dialog has no activator, so it cannot give the focus back by itself
let asking: HTMLElement | null = null
watch(current, async (options) => {
  if (options) {
    shown.value = options as ConfirmOptions
    asking = document.activeElement as HTMLElement | null
    return
  }
  await nextTick()
  if (asking?.isConnected) asking.focus({ preventScroll: true })
  asking = null
}, { flush: 'sync' })

// leaving the page (e.g. browser back) is not an agreement
watch(() => route.fullPath, () => settle(false))

const cancelButton = ref<{ $el: HTMLElement } | null>(null)
</script>

<template>
  <v-dialog
    :model-value="current !== null"
    max-width="480"
    @update:model-value="settle(false)"
    @after-enter="cancelButton?.$el.focus()"
  >
    <v-card v-if="shown" role="alertdialog" :aria-label="shown.title">
      <v-card-title class="text-none text-wrap">{{ shown.title }}</v-card-title>
      <v-card-text>
        <p v-if="shown.text">{{ shown.text }}</p>
        <dl v-if="shown.details?.length" class="details mt-3">
          <template v-for="detail in shown.details" :key="detail.label">
            <dt class="text-medium-emphasis">{{ detail.label }}</dt>
            <dd>{{ detail.value }}</dd>
          </template>
        </dl>
      </v-card-text>
      <v-card-actions>
        <v-spacer />
        <v-btn ref="cancelButton" variant="text" @click="settle(false)">
          {{ t('confirm.cancel') }}
        </v-btn>
        <v-btn
          :color="shown.danger ? 'error' : 'primary'"
          variant="tonal"
          @click="settle(true)"
        >
          {{ shown.confirmLabel }}
        </v-btn>
      </v-card-actions>
    </v-card>
  </v-dialog>
</template>

<style scoped>
.details {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 16px;
}
.details dd {
  white-space: pre-line;
  word-break: break-all;
}
</style>
