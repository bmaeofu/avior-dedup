<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { useI18n } from 'vue-i18n'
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

const props = defineProps<{
  modelValue: boolean
  // current field value — the dialog opens there when it is a valid path
  initialPath?: string
  // saved source paths offered as jump targets above the directory list
  savedPaths?: string[]
}>()
const emit = defineEmits<{
  (e: 'update:modelValue', value: boolean): void
  (e: 'select', path: string): void
}>()

const { t } = useI18n()
const current = ref<BrowseResponse | null>(null)
const loading = ref(false)
const error = ref<string | null>(null)

// saved host/UNC paths (//UMS/...) are not browsable; absolute local paths are
// (the server still confines the walk to /media). Accepts POSIX paths and
// Windows drive paths so the component works in local dev too.
function isBrowsablePath(path: string): boolean {
  return /^\/(?!\/)/.test(path) || /^[A-Za-z]:[\\/]/.test(path)
}

const saved = computed(() =>
  (props.savedPaths ?? []).map((path) => path.trim()).filter(isBrowsablePath))

async function load(path?: string) {
  loading.value = true
  error.value = null
  try {
    const query = path ? `?path=${encodeURIComponent(path)}` : ''
    current.value = await readJson<BrowseResponse>(await fetch(`/api/fs/dirs${query}`))
  } catch (e) {
    error.value = t('path.browseFailed', { reason: e instanceof Error ? e.message : String(e) })
  } finally {
    loading.value = false
  }
}

async function openAtStart() {
  const start = (props.initialPath ?? '').trim()
  if (isBrowsablePath(start)) {
    // continue from the currently selected / saved path; fall back to root
    // when it no longer exists or lies outside /media
    await load(start)
    if (error.value) {
      error.value = null
      await load()
    }
  } else {
    await load()
  }
}

watch(() => props.modelValue, (open) => {
  if (open) {
    void openAtStart()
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
        <v-card-title>{{ t('path.pick') }}</v-card-title>
        <v-card-subtitle>{{ t('path.pickHint') }}</v-card-subtitle>
      </v-card-item>
      <v-divider />
      <v-card-text>
        <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>

        <template v-if="saved.length">
          <div class="text-caption text-medium-emphasis mb-1">{{ t('path.saved') }}</div>
          <div class="d-flex flex-wrap ga-2 mb-3 saved-paths">
            <v-chip
              v-for="path in saved"
              :key="path"
              size="small"
              variant="tonal"
              prepend-icon="mdi-folder"
              :title="path"
              @click="load(path)"
            >
              {{ path }}
            </v-chip>
          </div>
        </template>

        <div class="d-flex align-center ga-2 mb-3">
          <v-btn
            size="small"
            variant="tonal"
            prepend-icon="mdi-arrow-up"
            :disabled="!current?.parent || loading"
            @click="load(current?.parent ?? undefined)"
          >
            {{ t('path.up') }}
          </v-btn>
          <code class="text-body-2 flex-grow-1 text-truncate">{{ current?.path ?? '/media' }}</code>
        </div>

        <!-- actions sit above the list: a long folder list scrolls inside the
             dialog and never pushes the buttons below the fold -->
        <div class="d-flex justify-end ga-2 mb-3">
          <v-btn variant="text" @click="close">{{ t('confirm.cancel') }}</v-btn>
          <v-btn color="primary" variant="tonal" :disabled="!current || !!error" @click="choose">
            {{ t('path.choose') }}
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
          <v-list-item v-else-if="loading" :title="t('path.loading')" />
          <v-list-item v-else-if="current" :title="t('path.noFolders')" />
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

.saved-paths {
  max-height: 22vh;
  overflow-y: auto;
}
</style>
