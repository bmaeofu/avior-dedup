<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ActiveRunNotice from '../components/ActiveRunNotice.vue'
import HelpButton from '../components/HelpButton.vue'
import LoadState from '../components/LoadState.vue'
import PageCard from '../components/PageCard.vue'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import { useRunStart } from '../composables/useRunStart'
import type { MoveTranscodedStatus } from '../types'

const { t } = useI18n()
const { loadStatus, loadUndoHistory } = useMoveTranscoded()
const { starting, error, submit } = useRunStart('move_transcoded')

const status = ref<MoveTranscodedStatus | null>(null)
const undoFiles = ref<string[] | null>(null)
const undoLoading = ref(false)
const undoError = ref<string | null>(null)
const undoFile = ref<string | null>(null)
const undoTried = ref(false)

// the file of the last apply; older ones are numbered archives
const hasCurrentUndo = computed(() =>
  undoFiles.value?.some((path) => !/(^|[\\/])undo_[^\\/]*\.txt$/.test(path)) ?? false)
const undoMissing = computed(() => !undoFile.value && !hasCurrentUndo.value)
const undoHint = computed(() => {
  if (undoFiles.value?.length === 0) return t('transcoded.undo.none')
  return hasCurrentUndo.value ? t('transcoded.undo.hint') : undefined
})

async function loadUndo() {
  undoLoading.value = true
  undoError.value = null
  try {
    undoFiles.value = await loadUndoHistory()
  } catch (e) {
    undoError.value = t('common.loadFailed', { reason: e instanceof Error ? e.message : String(e) })
  } finally {
    undoLoading.value = false
  }
}

onMounted(() => {
  void loadUndo()
  // only shown for information; a start reports its own errors
  loadStatus().then((value) => { status.value = value }).catch(() => {})
})

const version = computed(() => [
  status.value?.version && `avior-dedup ${status.value.version}`,
  status.value?.commit && `Commit ${status.value.commit}`,
].filter(Boolean).join(' · '))

function undo() {
  undoTried.value = true
  if (undoMissing.value) return
  void submit({ kind: 'undo', ...(undoFile.value ? { undo_file: undoFile.value } : {}) }, 'undo')
}
</script>

<template>
  <div>
    <ActiveRunNotice module="move_transcoded" :recheck="error" />
    <PageCard :title="t('nav.newRun')" :error="error">
      <section>
        <h3>Scan</h3>
        <p>{{ t('transcoded.scan.text') }}</p>
        <p class="text-medium-emphasis">{{ t('transcoded.scan.archives') }}</p>
        <v-btn color="primary" prepend-icon="mdi-magnify" :disabled="starting" @click="submit({ kind: 'scan' }, 'scan')">
          {{ t('transcoded.scan.start') }}
        </v-btn>
      </section>

      <section>
        <h3>Apply</h3>
        <p>
          {{ t('transcoded.apply.text') }}
          <router-link to="/movetranscoded/plan">{{ t('transcoded.apply.plan') }}</router-link>
        </p>
        <v-btn color="warning" prepend-icon="mdi-folder-move" :disabled="starting" @click="submit({ kind: 'apply' }, 'apply')">
          {{ t('transcoded.apply.start') }}
        </v-btn>
      </section>

      <section>
        <h3>Undo</h3>
        <p>{{ t('transcoded.undo.text') }}</p>
        <LoadState :loading="undoLoading" :loaded="false" :error="undoError" @retry="loadUndo" />
        <v-select
          v-model="undoFile"
          :items="undoFiles ?? []"
          :label="t('confirm.undoFile')"
          :hint="undoHint"
          :error-messages="undoTried && undoMissing ? t('transcoded.undo.required') : undefined"
          :disabled="!undoFiles?.length"
          persistent-hint
          hide-details="auto"
          clearable
          class="undo-file mb-3"
        >
          <template #append>
            <HelpButton :title="t('confirm.undoFile')" :help="t('transcoded.help.undoFile')" />
          </template>
        </v-select>
        <v-btn color="warning" prepend-icon="mdi-undo" :disabled="starting || !undoFiles?.length" @click="undo">
          {{ t('transcoded.undo.start') }}
        </v-btn>
      </section>

      <template v-if="status" #footer>
        <v-divider class="mb-3" />
        <div class="text-body-2 text-medium-emphasis config">
          {{ t('transcoded.config', { path: status.config_path }) }}
          <template v-if="version"><br>{{ version }}</template>
        </div>
      </template>
    </PageCard>
  </div>
</template>

<style scoped>
section {
  margin-bottom: 32px;
}
section p {
  max-width: 70ch;
  margin-bottom: 12px;
}
.undo-file {
  max-width: 620px;
}
.config {
  word-break: break-word;
}
</style>
