<script setup lang="ts">
import { ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRoute } from 'vue-router'
import { useConfirm, type ConfirmOptions } from '../composables/useConfirm'

const { current, settle } = useConfirm()
const route = useRoute()
const { t } = useI18n()

// keeps the content in place while the dialog fades out
const shown = ref<ConfirmOptions | null>(null)
watch(current, (options) => {
  if (options) shown.value = options as ConfirmOptions
})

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
        <v-btn ref="cancelButton" variant="text" class="text-none" @click="settle(false)">
          {{ t('confirm.cancel') }}
        </v-btn>
        <v-btn
          :color="shown.danger ? 'error' : 'primary'"
          variant="tonal"
          class="text-none"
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
  word-break: break-all;
}
</style>
