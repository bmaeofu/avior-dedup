<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import HelpButton from './HelpButton.vue'

const props = defineProps<{
  modelValue: string[]
  label?: string
  help?: string
}>()

const { t } = useI18n()

// config keys with a readable name; other labels are shown as they are
const labelMap: Record<string, string> = {
  series_keep_episode_nos: 'list.label.seriesKeepEpisodeNos',
  episode_keep_keywords: 'list.label.episodeKeepKeywords',
  episode_keep_keywords_years: 'list.label.episodeKeepKeywordsYears',
  source_paths: 'list.label.sourcePaths',
  target_paths: 'list.label.targetPaths',
  dest_paths: 'list.label.targetPaths',
}

const displayLabel = computed(() => {
  if (!props.label) return ''
  return props.label in labelMap ? t(labelMap[props.label]) : props.label
})

const emit = defineEmits<{
  'update:modelValue': [value: string[]]
  /** Whether a field holds text that is not part of the list yet. */
  'update:pending': [value: boolean]
}>()

const newItem = ref('')
const editingIndex = ref<number | null>(null)
const editValue = ref('')

const pending = computed(() =>
  newItem.value.trim() !== ''
  || (editingIndex.value !== null && editValue.value.trim() !== props.modelValue[editingIndex.value]))
// sync: the last change must still be reported when the editor is removed right after
watch(pending, (value) => emit('update:pending', value), { flush: 'sync' })
onBeforeUnmount(() => { if (pending.value) emit('update:pending', false) })

// Taking over text adds a row and moves everything below it. While the mouse
// button is down that would pull the button away from under the pointer and
// the browser would not fire its click, so the text waits for that click.
let pressed = false
const onPress = () => { pressed = true }
const onRelease = () => { pressed = false }
onMounted(() => {
  window.addEventListener('mousedown', onPress, true)
  window.addEventListener('mouseup', onRelease, true)
})
onBeforeUnmount(() => {
  window.removeEventListener('mousedown', onPress, true)
  window.removeEventListener('mouseup', onRelease, true)
})

function onLeave(commit: () => void) {
  // only the window lost the focus; the field gets it back later
  if (!document.hasFocus()) return
  if (!pressed) {
    commit()
    return
  }
  let timer: ReturnType<typeof setTimeout> | undefined
  const finish = () => {
    clearTimeout(timer)
    window.removeEventListener('click', finish, true)
    commit()
  }
  // captured on the window: runs before the clicked button's own handler
  window.addEventListener('click', finish, true)
  // released elsewhere: no click follows
  window.addEventListener('mouseup', () => { timer = setTimeout(finish, 50) }, { capture: true, once: true })
}

function addItem() {
  const val = newItem.value.trim()
  if (val && !props.modelValue.includes(val)) {
    emit('update:modelValue', [...props.modelValue, val])
  }
  newItem.value = ''
}

/** Several lines at once become several entries; a single line pastes as usual. */
function onPaste(event: ClipboardEvent) {
  const lines = (event.clipboardData?.getData('text') ?? '')
    .split(/\r?\n/).map((line) => line.trim()).filter(Boolean)
  if (lines.length < 2) return
  event.preventDefault()
  emit('update:modelValue', [...new Set([...props.modelValue, ...lines])])
}

function removeItem(index: number) {
  const updated = [...props.modelValue]
  updated.splice(index, 1)
  emit('update:modelValue', updated)
  if (editingIndex.value === index) editingIndex.value = null
}

function startEdit(index: number) {
  editingIndex.value = index
  editValue.value = props.modelValue[index]
}

function commitEdit() {
  if (editingIndex.value === null) return
  const index = editingIndex.value
  const val = editValue.value.trim()
  if (val && val !== props.modelValue[index]) {
    // an edit must never create a duplicate entry
    const duplicate = props.modelValue.some((item, idx) => idx !== index && item === val)
    if (!duplicate) {
      const updated = [...props.modelValue]
      updated[index] = val
      emit('update:modelValue', updated)
    }
  }
  editingIndex.value = null
}
</script>

<template>
  <v-card>
    <template v-if="label || help">
      <v-card-item>
        <v-card-title class="text-subtitle-1 d-flex flex-wrap align-center ga-1">
          <template v-if="label">
            {{ displayLabel }}
            <!-- the key to look for in the config file -->
            <code v-if="label !== displayLabel" class="text-body-2 text-medium-emphasis ml-1">{{ label }}</code>
          </template>
          <v-spacer v-if="label" />
          <HelpButton v-if="help" :title="displayLabel || t('list.options')" :help="help" />
        </v-card-title>
      </v-card-item>
      <v-divider />
    </template>
    <v-list density="compact" class="py-0" bg-color="transparent">
      <v-list-item
        v-for="(item, i) in modelValue"
        :key="i"
        @dblclick="startEdit(i)"
      >
        <template v-if="editingIndex === i">
          <v-text-field
            v-model="editValue"
            variant="plain"
            hide-details
            autofocus
            class="text-body-2"
            @keydown.enter.prevent="commitEdit"
            @keydown.esc.prevent="editingIndex = null"
            @blur="onLeave(commitEdit)"
          />
        </template>
        <v-list-item-title v-else class="text-body-2">{{ item }}</v-list-item-title>
        <template #append>
          <v-btn
            v-if="editingIndex !== i"
            icon="mdi-pencil"
            size="x-small"
            variant="text"
            :aria-label="t('list.edit', { item })"
            @click="startEdit(i)"
          />
          <v-btn
            icon="mdi-close"
            size="x-small"
            variant="text"
            :aria-label="t('list.remove', { item })"
            @click="removeItem(i)"
          />
        </template>
      </v-list-item>
      <v-list-item v-if="modelValue.length === 0">
        <v-list-item-title class="text-body-2 text-medium-emphasis">{{ t('list.empty') }}</v-list-item-title>
      </v-list-item>
    </v-list>
    <v-divider />
    <div class="pa-3">
      <v-text-field
        v-model="newItem"
        :placeholder="t('list.placeholder')"
        :aria-label="t('list.placeholder')"
        hide-details
        @keydown.enter.prevent="addItem"
        @keydown.esc.prevent="newItem = ''"
        @blur="onLeave(addItem)"
        @paste="onPaste"
      >
        <template #append-inner>
          <v-btn
            icon="mdi-plus"
            size="small"
            variant="text"
            :aria-label="t('list.add')"
            @click="addItem"
          />
        </template>
      </v-text-field>
    </div>
  </v-card>
</template>
