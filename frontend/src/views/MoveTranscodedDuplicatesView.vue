<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ActiveRunNotice from '../components/ActiveRunNotice.vue'
import HelpButton from '../components/HelpButton.vue'
import PageCard from '../components/PageCard.vue'
import ReportPanel from '../components/ReportPanel.vue'
import SingleMovieGroups from '../components/SingleMovieGroups.vue'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import { useRunStart } from '../composables/useRunStart'

const { t } = useI18n()
const { loadMergeReport, loadCollapseReport, loadSingleMovieReport } = useMoveTranscoded()
const { starting, error, submit } = useRunStart('move_transcoded')

// the clear button sets null
const only = ref<string | null>('')
function merge(kind: 'merge_check' | 'merge_apply') {
  const filter = (only.value ?? '').trim()
  void submit({ kind, ...(filter ? { only: filter } : {}) }, kind)
}
function collapse(kind: 'collapse_check' | 'collapse_apply') {
  void submit({ kind }, kind)
}
</script>

<template>
  <div>
    <ActiveRunNotice module="move_transcoded" :recheck="error" />
    <PageCard :title="t('nav.duplicates')" :subtitle="t('transcoded.duplicates.subtitle')" :error="error">
      <v-alert type="info" variant="tonal" class="mb-6">{{ t('transcoded.duplicates.caseSensitive') }}</v-alert>

      <section>
        <h3>Merge</h3>
        <p>{{ t('transcoded.duplicates.merge') }}</p>
        <v-text-field
          v-model="only"
          :label="t('transcoded.duplicates.only')"
          :hint="t('transcoded.duplicates.onlyHint')"
          persistent-hint
          clearable
          hide-details="auto"
          class="only mb-3"
        >
          <template #append>
            <HelpButton :title="t('transcoded.duplicates.only')" :help="t('transcoded.duplicates.onlyHelp')" />
          </template>
        </v-text-field>
        <div class="d-flex flex-wrap ga-2">
          <v-btn color="primary" prepend-icon="mdi-magnify" :disabled="starting" @click="merge('merge_check')">
            {{ t('transcoded.kind.merge_check') }}
          </v-btn>
          <v-btn color="warning" prepend-icon="mdi-folder-move" :disabled="starting" @click="merge('merge_apply')">
            {{ t('transcoded.kind.merge_apply') }}
          </v-btn>
        </div>
        <ReportPanel :fetch-report="loadMergeReport" />
      </section>

      <section>
        <h3>Collapse</h3>
        <p>{{ t('transcoded.duplicates.collapse') }}</p>
        <div class="d-flex flex-wrap ga-2">
          <v-btn color="primary" prepend-icon="mdi-magnify" :disabled="starting" @click="collapse('collapse_check')">
            {{ t('transcoded.kind.collapse_check') }}
          </v-btn>
          <v-btn color="warning" prepend-icon="mdi-folder-move" :disabled="starting" @click="collapse('collapse_apply')">
            {{ t('transcoded.kind.collapse_apply') }}
          </v-btn>
        </div>
        <ReportPanel :fetch-report="loadCollapseReport" />
      </section>

      <section>
        <h3>{{ t('transcoded.single.title') }}</h3>
        <p>{{ t('transcoded.single.text') }}</p>
        <SingleMovieGroups
          :busy="starting"
          @start="submit({ kind: 'single_movie_apply', targets: $event }, 'single_movie_apply')"
        />
        <ReportPanel :fetch-report="loadSingleMovieReport" />
      </section>
    </PageCard>
  </div>
</template>

<style scoped>
section {
  margin-bottom: 40px;
}
section > p {
  max-width: 70ch;
  margin-bottom: 12px;
}
.only {
  max-width: 620px;
}
</style>
