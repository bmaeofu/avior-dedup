<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ConfigEditor from '../components/ConfigEditor.vue'
import PageCard from '../components/PageCard.vue'

const { t } = useI18n()
const tab = ref('ignored_files')

const tabs = computed(() => [
  { value: 'ignored_files', title: t('dedup.settings.ignoredFiles'), icon: 'mdi-file-hidden', columns: 2 },
  { value: 'ignored_dirs', title: t('nav.ignoredDirs'), icon: 'mdi-folder-hidden', columns: 2 },
  { value: 'semantic_prefixes', title: t('dedup.field.semantic_prefixes'), icon: 'mdi-format-letter-case', columns: 1 },
  { value: 'episode_keywords', title: t('dedup.settings.episodes'), icon: 'mdi-tag-text', columns: 2 },
  { value: 'path_suggestions', title: t('path.suggestions'), icon: 'mdi-folder-star', columns: 1 },
])
</script>

<template>
  <PageCard :title="t('nav.settings')">
    <v-tabs v-model="tab" color="primary" class="mb-4">
      <v-tab v-for="entry in tabs" :key="entry.value" :value="entry.value" :prepend-icon="entry.icon">
        {{ entry.title }}
      </v-tab>
    </v-tabs>
    <v-tabs-window v-model="tab">
      <v-tabs-window-item v-for="entry in tabs" :key="entry.value" :value="entry.value">
        <ConfigEditor :config-name="entry.value" :columns="entry.columns" />
      </v-tabs-window-item>
    </v-tabs-window>
  </PageCard>
</template>
