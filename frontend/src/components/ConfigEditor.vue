<script setup lang="ts">
import { onMounted, ref, computed, watch } from 'vue'
import { useConfig } from '../composables/useConfig'
import ListEditor from './ListEditor.vue'

const props = defineProps<{
  configName: string
  columns?: number
}>()

const dictKeys = computed(() => {
  if (!localData.value || !isDict.value) return []
  return Object.keys(localData.value)
})

const leftKeys = computed(() => dictKeys.value.filter((_, i) => i % 2 === 0))
const rightKeys = computed(() => dictKeys.value.filter((_, i) => i % 2 === 1))

const { data, loading, saving, error, saved, load, save } = useConfig(props.configName)
const localData = ref<any>(null)
// original type per scalar dict key — a text field always yields strings,
// but numbers and booleans must round-trip as numbers and booleans
const originalTypes = ref<Record<string, string>>({})

onMounted(() => {
  load()
})

watch(data, (val) => {
  if (val !== null) {
    localData.value = JSON.parse(JSON.stringify(val))
    const types: Record<string, string> = {}
    if (localData.value && typeof localData.value === 'object' && !Array.isArray(localData.value)) {
      for (const [key, value] of Object.entries(localData.value)) {
        types[key] = typeof value
      }
    }
    originalTypes.value = types
  }
})

const isDict = computed(() =>
  localData.value !== null && typeof localData.value === 'object' && !Array.isArray(localData.value)
)

const isList = computed(() => Array.isArray(localData.value))

function updateList(newVal: string[]) {
  localData.value = newVal
}

function updateDictKey(key: string, newVal: string[]) {
  localData.value[key] = newVal
}

function setDictValue(key: string, raw: unknown): void {
  const kind = originalTypes.value[key]
  if (kind === 'number') {
    const num = typeof raw === 'string' ? Number(raw) : Number(raw)
    localData.value[key] = raw === '' || Number.isNaN(num) ? raw : num
  } else if (kind === 'boolean') {
    localData.value[key] = typeof raw === 'string' ? raw === 'true' : Boolean(raw)
  } else {
    localData.value[key] = raw
  }
}

function handleSave() {
  save(localData.value)
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />

    <v-alert v-if="error" type="error" density="compact" class="mb-3">{{ error }}</v-alert>

    <template v-if="localData !== null && isList">
      <ListEditor :model-value="localData" @update:model-value="updateList" />
    </template>

    <template v-else-if="localData !== null && isDict && columns === 2">
      <div class="d-flex ga-4 flex-column flex-md-row align-start">
        <div class="flex-1-1-0">
          <div v-for="key in leftKeys" :key="key" class="mb-4">
            <ListEditor
              v-if="Array.isArray(localData[key])"
              :model-value="localData[key]"
              @update:model-value="(v: string[]) => updateDictKey(key, v)"
              :label="key"
            />
            <v-text-field
              v-else
              :model-value="localData[key]"
              :label="key"
              density="compact"
              variant="outlined"
              @update:model-value="(v: unknown) => setDictValue(String(key), v)"
            />
          </div>
        </div>
        <div class="flex-1-1-0">
          <div v-for="key in rightKeys" :key="key" class="mb-4">
            <ListEditor
              v-if="Array.isArray(localData[key])"
              :model-value="localData[key]"
              @update:model-value="(v: string[]) => updateDictKey(key, v)"
              :label="key"
            />
            <v-text-field
              v-else
              :model-value="localData[key]"
              :label="key"
              density="compact"
              variant="outlined"
              @update:model-value="(v: unknown) => setDictValue(String(key), v)"
            />
          </div>
        </div>
      </div>
    </template>

    <template v-else-if="localData !== null && isDict">
      <div v-for="(value, key) in localData" :key="key" class="mb-4">
        <ListEditor
          v-if="Array.isArray(value)"
          :model-value="localData[key]"
          @update:model-value="(v: string[]) => updateDictKey(String(key), v)"
          :label="String(key)"
        />
            <v-text-field
              v-else
              :model-value="localData[key]"
              :label="String(key)"
              density="compact"
              variant="outlined"
              @update:model-value="(v: unknown) => setDictValue(String(key), v)"
            />
      </div>
    </template>

    <div class="d-flex align-center mt-4">
      <v-btn color="primary" :loading="saving" :disabled="loading" prepend-icon="mdi-content-save" @click="handleSave">
        Save
      </v-btn>
      <v-fade-transition>
        <v-chip v-if="saved" color="success" size="small" class="ml-3">
          <v-icon start>mdi-check</v-icon> Saved
        </v-chip>
      </v-fade-transition>
    </div>
  </div>
</template>
