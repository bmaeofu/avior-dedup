<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useSourceDirs } from '../composables/useSourceDirs'
import { ApiError } from '../lib/api'
import PathField from './PathField.vue'

/** Source path of a CLI module with its remembered paths as suggestions. */
const props = defineProps<{ module: 'add_rating' | 'scraper'; label: string; error?: string; help?: string }>()
const path = defineModel<string>({ required: true })

const { t } = useI18n()
const { dirs, load, add, remove } = useSourceDirs(props.module)

const busy = ref<'add' | 'remove' | null>(null)
const failure = ref<string | null>(null)
const message = ref<string | null>(null)

const suggestions = computed(() => dirs.value.map((dir) => dir.path))
const known = computed(() => suggestions.value.includes(path.value.trim()))

onMounted(async () => {
  try {
    await load()
    if (!path.value.trim() && suggestions.value.length > 0) path.value = suggestions.value[0]
  } catch {
    // Suggestions are optional; the field still accepts a path.
  }
})
watch(path, () => {
  failure.value = null
  message.value = null
})

async function onAdd() {
  busy.value = 'add'
  failure.value = null
  message.value = null
  try {
    await add(path.value.trim())
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) {
      message.value = t('path.alreadySaved')
      await load().catch(() => {})
    } else {
      failure.value = t('path.saveFailed', { reason: e instanceof Error ? e.message : String(e) })
    }
  } finally {
    busy.value = null
  }
}

async function onRemove() {
  busy.value = 'remove'
  failure.value = null
  message.value = null
  try {
    await remove(path.value.trim())
  } catch (e) {
    failure.value = t('path.removeFailed', { reason: e instanceof Error ? e.message : String(e) })
  } finally {
    busy.value = null
  }
}
</script>

<template>
  <div>
    <PathField v-model="path" :label="label" :suggestions="suggestions" :error="error" :help="help" />
    <div class="d-flex flex-wrap ga-2 mt-2">
      <v-btn
        size="small"
        variant="tonal"
        prepend-icon="mdi-bookmark-plus-outline"
        :loading="busy === 'add'"
        :disabled="!path.trim() || known || busy !== null"
        @click="onAdd"
      >
        {{ t('path.save') }}
      </v-btn>
      <v-btn
        size="small"
        variant="tonal"
        prepend-icon="mdi-bookmark-remove-outline"
        :loading="busy === 'remove'"
        :disabled="!known || busy !== null"
        @click="onRemove"
      >
        {{ t('path.remove') }}
      </v-btn>
    </div>
    <v-alert v-if="failure" type="error" variant="tonal" density="compact" class="mt-2">{{ failure }}</v-alert>
    <v-alert v-if="message" type="info" variant="tonal" density="compact" class="mt-2">{{ message }}</v-alert>
  </div>
</template>
