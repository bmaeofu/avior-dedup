<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import MoveTranscodedConfigEditor from '../components/MoveTranscodedConfigEditor.vue'
import { useConfirm } from '../composables/useConfirm'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'

const { loadConfig, validateConfig, saveConfig } = useMoveTranscoded()
const { confirm } = useConfirm()

const mode = ref<'structured' | 'yaml'>('structured')
const data = ref<Record<string, unknown>>({})
const yamlText = ref('')
// snapshot of the last loaded/saved YAML — detects unsaved textarea edits
const savedYaml = ref('')
const structuredDirty = ref(false)
const yamlDirty = computed(() => yamlText.value !== savedYaml.value)
const error = ref<string | null>(null)
const message = ref<string | null>(null)
const loading = ref(true)
const busy = ref(false)

async function refresh() {
  error.value = null
  try {
    const config = await loadConfig()
    data.value = config.data
    yamlText.value = config.yaml
    savedYaml.value = config.yaml
    structuredDirty.value = false
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Die Konfiguration konnte nicht geladen werden.'
  } finally {
    loading.value = false
  }
}

/** Reload on request; unsaved edits are only dropped after a question. */
async function reload() {
  if ((structuredDirty.value || yamlDirty.value) && !(await confirm({
    title: 'Ungespeicherte Änderungen verwerfen?',
    text: 'Es gibt ungespeicherte Änderungen. Neu laden verwirft sie.',
    confirmLabel: 'Verwerfen',
  }))) return
  await refresh()
}

async function check() {
  busy.value = true
  error.value = null
  message.value = null
  try {
    await validateConfig(yamlText.value)
    message.value = 'Konfiguration ist gültig'
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Die Konfiguration ist ungültig.'
  } finally {
    busy.value = false
  }
}

async function persist(raw: string) {
  busy.value = true
  error.value = null
  message.value = null
  try {
    await saveConfig(raw)
    message.value = 'Konfiguration gespeichert'
    await refresh()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Die Konfiguration konnte nicht gespeichert werden.'
  } finally {
    busy.value = false
  }
}

function saveStructured(raw: string) {
  void persist(raw)
}

function cancelStructured() {
  message.value = 'Änderungen verworfen'
}

/**
 * Mode switch with an unsaved-edit guard: leaving a mode with unsaved
 * changes must be a deliberate discard, never a silent one.
 */
async function onModeChange(next: string | undefined) {
  if (next === mode.value || next === undefined) return
  const leavingDirty = mode.value === 'structured' ? structuredDirty.value : yamlDirty.value
  if (leavingDirty
    && !(await confirm({
      title: 'Ungespeicherte Änderungen verwerfen?',
      text: 'Es gibt ungespeicherte Änderungen. Beim Moduswechsel werden sie verworfen.',
      confirmLabel: 'Verwerfen',
    }))) {
    return
  }
  // the edits were discarded on purpose — do not ask about them again
  structuredDirty.value = false
  yamlText.value = savedYaml.value
  mode.value = next as 'structured' | 'yaml'
}

function saveYaml() {
  void persist(yamlText.value)
}

onMounted(() => {
  void refresh()
})
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Konfiguration</v-card-title>
      <v-card-subtitle>Pfade, Quellen, Genres und Regelwerke der Konfigurationsdatei.</v-card-subtitle>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <v-alert v-if="message" type="success" variant="tonal" class="mb-3">{{ message }}</v-alert>

      <div class="d-flex align-center flex-wrap ga-2 mb-4">
        <v-btn-toggle
          :model-value="mode"
          density="compact"
          variant="tonal"
          mandatory
          divided
          @update:model-value="onModeChange"
        >
          <v-btn value="structured" size="small" prepend-icon="mdi-format-list-bulleted">Structured</v-btn>
          <v-btn value="yaml" size="small" prepend-icon="mdi-code-braces">YAML</v-btn>
        </v-btn-toggle>
        <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" :loading="loading" @click="reload">
          Neu laden
        </v-btn>
      </div>

      <div v-if="loading" class="text-medium-emphasis">Konfiguration wird geladen …</div>

      <template v-else-if="mode === 'structured'">
        <MoveTranscodedConfigEditor
          :data="data"
          @save="saveStructured"
          @cancel="cancelStructured"
          @dirty="structuredDirty = $event"
        />
      </template>

      <template v-else>
        <v-textarea v-model="yamlText" rows="24" density="compact" class="config-yaml" spellcheck="false" />
        <div class="d-flex flex-wrap ga-2">
          <v-btn variant="tonal" :loading="busy" @click="check">Prüfen</v-btn>
          <v-btn color="primary" variant="tonal" :loading="busy" @click="saveYaml">Speichern</v-btn>
        </div>
      </template>
    </v-card-text>
  </v-card>
</template>

<style scoped>
.config-yaml :deep(textarea) {
  font-family: monospace;
  font-size: 0.8rem;
}
</style>
