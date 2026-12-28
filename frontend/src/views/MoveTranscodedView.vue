<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useRouter } from 'vue-router'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import { confirmStart } from '../lib/confirmRules'
import type { MoveTranscodedKind, MoveTranscodedStatus } from '../types'

const router = useRouter()
const { t } = useI18n()
const { start, loadStatus, loadUndoHistory } = useMoveTranscoded()

const status = ref<MoveTranscodedStatus | null>(null)
const undoFiles = ref<string[]>([])
const undoFile = ref<string | null>(null)
const error = ref<string | null>(null)
const message = ref<string | null>(null)
const busy = ref(false)

const headerText = computed(() => {
  if (!status.value) return ''
  const version = status.value.version ? `avior-dedup ${status.value.version}` : 'avior-dedup'
  const commit = status.value.commit ? `Commit ${status.value.commit}` : 'Commit unbekannt'
  return `Konfiguration: ${status.value.config_path} · ${version} · ${commit}`
})

async function refresh() {
  try {
    status.value = await loadStatus()
    undoFiles.value = await loadUndoHistory()
  } catch {
    // The header is display-only; starting a job still reports its own error.
  }
}

async function run(kind: MoveTranscodedKind, label: string) {
  const payload = kind === 'undo' && undoFile.value ? { undo_file: undoFile.value } : undefined
  if (!(await confirmStart('move_transcoded', kind, payload))) return
  busy.value = true
  error.value = null
  message.value = null
  try {
    const jobId = await start(kind, payload)
    message.value = `${label} gestartet`
    await router.push(`/movetranscoded/runs/${jobId}`)
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Der Lauf konnte nicht gestartet werden.'
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void refresh()
})
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Neuer Lauf</v-card-title>
      <v-card-subtitle>Transcodes in den TV-Pool verschieben und lose Serien gruppieren.</v-card-subtitle>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-card v-if="status" variant="tonal" class="mb-4">
        <v-card-text class="text-body-2">{{ headerText }}</v-card-text>
      </v-card>

      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <v-alert v-if="message" type="success" variant="tonal" class="mb-3">{{ message }}</v-alert>

      <div class="d-flex flex-wrap align-center ga-3">
        <v-btn color="primary" variant="tonal" :disabled="busy" @click="run('scan', 'Scan / Plan')">
          Scan / Plan
        </v-btn>
        <v-btn color="warning" variant="tonal" :disabled="busy" @click="run('apply', 'Apply')">
          Apply
        </v-btn>
        <v-btn color="warning" variant="tonal" :disabled="busy" @click="run('undo', 'Undo')">
          Undo
        </v-btn>
      </div>

      <v-select
        v-model="undoFile"
        class="mt-4"
        style="max-width: 620px;"
        :items="undoFiles"
        label="Undo-Datei"
        hint="Leer = aktuelle undo.txt aus der Konfiguration"
        persistent-hint
        clearable
        density="compact"
      />

      <p class="text-caption text-medium-emphasis mt-4">
        Merge und Collapse liegen in „{{ t('nav.duplicates') }}“. Scan schreibt den Plan, Apply führt
        „to_be_moved.txt“ aus und archiviert das Undo-Log.
      </p>
    </v-card-text>
  </v-card>
</template>
