<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ConfigEditor from '../components/ConfigEditor.vue'
import TemplateEditor from '../components/TemplateEditor.vue'

const { t } = useI18n()
const tab = ref('templates')
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">{{ t('nav.settings') }}</v-card-title>
    </v-card-item>
    <v-divider />
    <v-tabs v-model="tab" color="primary">
      <v-tab value="templates" prepend-icon="mdi-file-document-multiple" class="text-none">
        Templates
      </v-tab>
      <v-tab value="paths" prepend-icon="mdi-folder-star" class="text-none">
        Path Suggestions
      </v-tab>
      <v-tab value="ignored" prepend-icon="mdi-folder-remove" class="text-none">
        Ignored Directories
      </v-tab>
    </v-tabs>

    <v-card-text>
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
    </v-card-text>
  </v-card>
</template>
