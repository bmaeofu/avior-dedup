<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { useConfig } from '../composables/useConfig'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import ListEditor from './ListEditor.vue'
import SaveBar from './SaveBar.vue'

interface Template {
  name: string
  extensions: string[]
  search_expressions: string[]
}

const { data, loading, saving, error, saved, loaded, load, save } = useConfig('searchmove_templates')
const templates = ref<Template[]>([])
const expandedPanels = ref<number[]>([])

onMounted(async () => {
  await load()
  resetEdits()
})

// an empty file is read as null
const stored = computed(() => (data.value ?? []) as Template[])

// list editors holding text that is not part of their list yet, by template
const pending = ref<Record<number, boolean>>({})
const dirty = computed(() => loaded.value && (
  Object.values(pending.value).some(Boolean)
  || JSON.stringify(templates.value) !== JSON.stringify(stored.value)))
useUnsavedChanges(dirty)

/** (Re)start editing from the stored templates. */
function resetEdits() {
  templates.value = JSON.parse(JSON.stringify(stored.value))
}

function addTemplate() {
  templates.value.push({
    name: 'New template',
    extensions: ['.nfo'],
    search_expressions: [''],
  })
  expandedPanels.value = [templates.value.length - 1]
}

function removeTemplate(index: number) {
  templates.value.splice(index, 1)
}

function duplicateTemplate(index: number) {
  const copy = JSON.parse(JSON.stringify(templates.value[index]))
  copy.name = copy.name + ' (copy)'
  templates.value.splice(index + 1, 0, copy)
  expandedPanels.value = [index + 1]
}

function handleSave() {
  save(templates.value)
}
</script>

<template>
  <div>
    <v-progress-linear v-if="loading" indeterminate color="primary" />
    <v-alert v-if="error" type="error" density="compact" class="mb-3">{{ error }}</v-alert>

    <v-expansion-panels v-model="expandedPanels" variant="accordion">
      <v-expansion-panel
        v-for="(tmpl, i) in templates"
        :key="i"
      >
        <v-expansion-panel-title>
          <div class="d-flex align-center w-100">
            <span class="text-body-2">{{ tmpl.name || '(unnamed)' }}</span>
            <v-spacer />
            <v-chip size="x-small" variant="tonal" class="mr-2">
              {{ tmpl.extensions.join(', ') }}
            </v-chip>
            <v-chip size="x-small" variant="tonal">
              {{ tmpl.search_expressions.length }} expr
            </v-chip>
          </div>
        </v-expansion-panel-title>
        <v-expansion-panel-text>
          <v-row dense class="mb-3">
            <v-col cols="12" md="6">
              <v-text-field
                v-model="tmpl.name"
                label="Template name"
                hide-details
              />
            </v-col>
            <v-col cols="12" md="6">
              <v-combobox
                v-model="tmpl.extensions"
                label="Extensions"
                hide-details
                multiple
                chips
                closable-chips
                :items="['.nfo', '.mkv', '.txt', '.log']"
              />
            </v-col>
          </v-row>

          <ListEditor
            v-model="tmpl.search_expressions"
            @update:pending="pending[i] = $event"
            label="Search expressions"
          />
          <div class="text-caption text-medium-emphasis mt-2">
            Examples: <code>sibling:.nfo:exists</code>, <code>sibling:.nfo:!exists</code>,
            <code>fileext:.mkv</code>, <code>rating:&gt;7&amp;genre:*Action*</code>
          </div>

          <div class="d-flex mt-3">
            <v-btn
              size="small"
              variant="tonal"
              prepend-icon="mdi-content-copy"
              class="mr-2"
              @click="duplicateTemplate(i)"
            >
              Duplicate
            </v-btn>
            <v-btn
              size="small"
              variant="tonal"
              color="error"
              prepend-icon="mdi-delete"
              @click="removeTemplate(i)"
            >
              Remove
            </v-btn>
          </div>
        </v-expansion-panel-text>
      </v-expansion-panel>
    </v-expansion-panels>

    <SaveBar
      :dirty="dirty"
      :loaded="loaded"
      :saving="saving"
      :saved="saved"
      @save="handleSave"
      @discard="resetEdits"
    >
      <v-btn variant="tonal" prepend-icon="mdi-plus" :disabled="!loaded" @click="addTemplate">Add Template</v-btn>
    </SaveBar>
  </div>
</template>
