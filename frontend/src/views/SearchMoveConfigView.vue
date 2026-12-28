<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ConfigEditor from '../components/ConfigEditor.vue'
import PageCard from '../components/PageCard.vue'
import TemplateEditor from '../components/TemplateEditor.vue'

const { t } = useI18n()
const tab = ref('templates')
</script>

<template>
  <PageCard :title="t('nav.settings')">
    <v-tabs v-model="tab" color="primary" class="mb-4">
      <v-tab value="templates" prepend-icon="mdi-file-document-multiple">{{ t('searchmove.templates.title') }}</v-tab>
      <v-tab value="paths" prepend-icon="mdi-folder-star">{{ t('path.suggestions') }}</v-tab>
      <v-tab value="ignored" prepend-icon="mdi-folder-hidden">{{ t('nav.ignoredDirs') }}</v-tab>
    </v-tabs>
    <v-tabs-window v-model="tab">
      <v-tabs-window-item value="templates">
        <TemplateEditor />
      </v-tabs-window-item>
      <v-tabs-window-item value="paths">
        <ConfigEditor config-name="searchmove_paths" :columns="1" />
      </v-tabs-window-item>
      <v-tabs-window-item value="ignored">
        <ConfigEditor config-name="searchmove_ignored_dirs" :columns="1" />
      </v-tabs-window-item>
    </v-tabs-window>
  </PageCard>
</template>
