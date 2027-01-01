<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import DirectoryPicker from './DirectoryPicker.vue'
import HelpButton from './HelpButton.vue'

/** A path that can be typed, taken from suggestions or picked as a folder. */
defineProps<{ label: string; suggestions: string[]; icon?: string; error?: string; placeholder?: string; hint?: string; help?: string }>()
const path = defineModel<string>({ required: true })

const { t } = useI18n()
const pickerOpen = ref(false)
</script>

<template>
  <div class="d-flex align-start ga-2">
    <v-combobox
      :model-value="path"
      :items="suggestions"
      :label="label"
      :prepend-inner-icon="icon"
      :error-messages="error"
      :placeholder="placeholder ?? '/media'"
      :hint="hint"
      persistent-hint
      autocomplete="off"
      hide-details="auto"
      class="flex-grow-1"
      @update:model-value="path = $event ?? ''"
    >
      <template v-if="help" #append>
        <HelpButton :title="label" :help="help" />
      </template>
    </v-combobox>
    <v-btn
      icon="mdi-folder-open"
      size="small"
      variant="tonal"
      :aria-label="t('path.pick')"
      @click="pickerOpen = true"
    />
    <DirectoryPicker
      v-model="pickerOpen"
      :initial-path="path"
      :saved-paths="suggestions"
      @select="path = $event"
    />
  </div>
</template>
