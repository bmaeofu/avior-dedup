<script setup lang="ts">
import { ref } from 'vue'
import { useI18n } from 'vue-i18n'
import ConfigEditor from '../components/ConfigEditor.vue'

const { t } = useI18n()
const tab = ref('ignored_files')

const tabs = [
  { value: 'ignored_files', title: 'Ignored Files', icon: 'mdi-file-hidden', columns: 2 },
  { value: 'ignored_dirs', title: 'Ignored Dirs', icon: 'mdi-folder-hidden', columns: 2 },
    { value: 'semantic_prefixes', title: 'Semantic Prefixes', icon: 'mdi-format-letter-case', columns: 1 },
  { value: 'episode_keywords', title: 'Episode Keywords', icon: 'mdi-tag-text', columns: 2 },
  { value: 'path_suggestions', title: 'Path Suggestions', icon: 'mdi-folder-star', columns: 1 },
]
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">{{ t('nav.settings') }}</v-card-title>
    </v-card-item>
    <v-divider />
    <v-tabs v-model="tab" color="primary">
      <v-tab
        v-for="entry in tabs"
        :key="entry.value"
        :value="entry.value"
        :prepend-icon="entry.icon"
        class="text-none"
      >
        {{ entry.title }}
      </v-tab>
    </v-tabs>

    <v-card-text>
      <v-tabs-window v-model="tab">
        <v-tabs-window-item
          v-for="entry in tabs"
          :key="entry.value"
          :value="entry.value"
        >
          <ConfigEditor :config-name="entry.value" :columns="entry.columns" />
        </v-tabs-window-item>
      </v-tabs-window>
    </v-card-text>
  </v-card>
</template>
