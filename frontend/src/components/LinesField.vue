<script setup lang="ts">
import { ref, watch } from 'vue'
import HelpButton from './HelpButton.vue'

/** A list edited as text, one entry per line. */
const props = defineProps<{ label: string; modelValue: string[]; hint?: string; rows?: number; help?: string }>()
const emit = defineEmits<{ 'update:modelValue': [lines: string[]] }>()

const linesOf = (value: string) => value.split('\n').map((line) => line.trim()).filter(Boolean)
const text = ref(props.modelValue.join('\n'))
const focused = ref(false)

/** Follow the list, but never rewrite the text somebody is typing. */
function sync() {
  if (focused.value || linesOf(text.value).join('\n') === props.modelValue.join('\n')) return
  text.value = props.modelValue.join('\n')
}
watch(() => props.modelValue, sync)

function onInput(value: string) {
  text.value = value
  emit('update:modelValue', linesOf(value))
}
function onBlur() {
  focused.value = false
  sync()
}
</script>

<template>
  <v-textarea
    :model-value="text"
    :label="label"
    :hint="hint"
    :rows="rows ?? 4"
    persistent-hint
    hide-details="auto"
    spellcheck="false"
    class="mb-4"
    @update:model-value="onInput"
    @focus="focused = true"
    @blur="onBlur"
  >
    <template v-if="help" #append>
      <HelpButton :title="label" :help="help" />
    </template>
  </v-textarea>
</template>
