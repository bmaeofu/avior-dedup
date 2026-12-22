<script setup lang="ts">
import { ref, watch } from 'vue'
import { readJson } from '../lib/api'

interface DirEntry {
  name: string
  path: string
}

interface BrowseResponse {
  path: string
  parent: string | null
  dirs: DirEntry[]
}

const props = defineProps<{ modelValue: boolean }>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'select', path: string): void
}>()

const current = ref<BrowseResponse | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)

async function load(path?: string) {
  loading.value = true
  error.value = null
  try {
    const query = path ? `?path=${encodeURIComponent(path)}` : ''
    current.value = await readJson<BrowseResponse>(await fetch(`/api/fs/dirs${query}`))
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Verzeichnisse konnten nicht geladen werden.'
  } finally {
    loading.value = false
  }
}

watch(() => props.modelValue, (open) => {
  if (open) {
    // always start at the root so a stale previous selection is not carried in
    void load()
  }
})

function close() {
  emit('update:modelValue', false)
}

function choose() {
  if (!current.value || error.value) return
  emit('select', current.value.path)
  close()
}
</script>

<template>
  <v-dialog :model-value="modelValue" max-width="620" @update:model-value="emit('update:modelValue', $event)">
    <v-card>
      <v-card-item>
        <v-card-title class="text-none">Verzeichnis auswählen</v-card-title>
        <v-card-subtitle>Nur Verzeichnisse unter <code>/media</code> — Auswahl füllt das Quellfeld.</v-card-subtitle>
      </v-card-item>
      <v-divider />
      <v-card-text>
        <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>

        <div class="d-flex align-center ga-2 mb-3">
          <v-btn
            size="small"
            variant="tonal"
            prepend-icon="mdi-arrow-up"
            :disabled="!current?.parent || loading"
            @click="load(current?.parent ?? undefined)"
          >
            Übergeordnet
          </v-btn>
          <code class="text-body-2 flex-grow-1 text-truncate">{{ current?.path ?? '/media' }}</code>
        </div>

        <!-- actions sit above the list: a long folder list scrolls inside the
             dialog and never pushes Abbrechen/Auswählen below the fold -->
        <div class="d-flex justify-end ga-2 mb-3">
          <v-btn variant="text" @click="close">Abbrechen</v-btn>
          <v-btn color="primary" variant="tonal" :disabled="!current || !!error" @click="choose">
            Auswählen
          </v-btn>
        </div>

        <v-list density="compact" class="border rounded directory-list">
          <template v-if="current && current.dirs.length">
            <v-list-item
              v-for="dir in current.dirs"
              :key="dir.path"
              :title="dir.name"
              prepend-icon="mdi-folder"
              :loading="loading"
              @click="load(dir.path)"
            />
          </template>
          <v-list-item v-else-if="loading" title="Lade …" />
          <v-list-item v-else-if="current" title="Keine Unterverzeichnisse" />
        </v-list>
      </v-card-text>
    </v-card>
  </v-dialog>
</template>

<style scoped>
/* the directory list gets its own scroll region so the dialog header,
   breadcrumb and action buttons stay visible */
.directory-list {
  max-height: 55vh;
  overflow-y: auto;
}
</style>
