<script setup lang="ts">
import { computed, ref, onMounted } from 'vue'
import { useI18n } from 'vue-i18n'
import { useConfig } from '../composables/useConfig'
import { useConfirm } from '../composables/useConfirm'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import HelpButton from './HelpButton.vue'
import ListEditor from './ListEditor.vue'
import LoadState from './LoadState.vue'
import SaveBar from './SaveBar.vue'

interface Template {
  name: string
  extensions: string[]
  search_expressions: string[]
}

const { t } = useI18n()
const { confirm } = useConfirm()
const { data, loading, saving, error, saved, loaded, load, save } = useConfig('searchmove_templates')
const templates = ref<Template[]>([])
const expandedPanels = ref<number[]>([])

async function reload() {
  await load()
  resetEdits()
}
onMounted(reload)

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
    name: t('searchmove.templates.newName'),
    extensions: ['.nfo'],
    search_expressions: [''],
  })
  expandedPanels.value = [templates.value.length - 1]
}

async function removeTemplate(index: number) {
  const template = templates.value[index]
  if (template.search_expressions.some((entry) => entry.trim())) {
    const agreed = await confirm({
      title: t('searchmove.templates.removeTitle', { name: template.name }),
      text: t('searchmove.templates.removeText'),
      confirmLabel: t('searchmove.templates.remove'),
      danger: true,
    })
    if (!agreed) return
  }
  const current = templates.value.indexOf(template)
  if (current >= 0) templates.value.splice(current, 1)
}

function duplicateTemplate(index: number) {
  const copy = JSON.parse(JSON.stringify(templates.value[index]))
  copy.name = t('searchmove.templates.copyName', { name: copy.name })
  templates.value.splice(index + 1, 0, copy)
  expandedPanels.value = [index + 1]
}

function handleSave() {
  save(templates.value)
}
</script>

<template>
  <div>
    <LoadState :loading="loading" :loaded="loaded" :error="error" @retry="reload" />

    <v-expansion-panels v-model="expandedPanels" variant="accordion">
      <v-expansion-panel
        v-for="(tmpl, i) in templates"
        :key="i"
      >
        <v-expansion-panel-title>
          <div class="d-flex flex-wrap align-center ga-1 w-100">
            <span class="text-body-2 template-name">{{ tmpl.name || t('searchmove.templates.unnamed') }}</span>
            <v-chip size="x-small" variant="tonal" class="flex-shrink-0">
              {{ tmpl.extensions.join(', ') }}
            </v-chip>
            <v-chip size="x-small" variant="tonal" class="flex-shrink-0 mr-2">
              {{ t('searchmove.templates.expressions', tmpl.search_expressions.length) }}
            </v-chip>
          </div>
        </v-expansion-panel-title>
        <v-expansion-panel-text>
          <v-row dense class="mb-3">
            <v-col cols="12" md="6">
              <v-text-field
                v-model="tmpl.name"
                :label="t('searchmove.templates.name')"
                hide-details
              >
                <template #append>
                  <HelpButton
                    :title="t('searchmove.templates.name')"
                    :help="t('searchmove.help.templateName')"
                  />
                </template>
              </v-text-field>
            </v-col>
            <v-col cols="12" md="6">
              <v-combobox
                v-model="tmpl.extensions"
                :label="t('searchmove.field.extensions')"
                hide-details
                multiple
                chips
                closable-chips
                :items="['.nfo', '.mkv', '.txt', '.log']"
              >
                <template #append>
                  <HelpButton
                    :title="t('searchmove.field.extensions')"
                    :help="t('searchmove.help.templateExtensions')"
                  />
                </template>
              </v-combobox>
            </v-col>
          </v-row>

          <ListEditor
            v-model="tmpl.search_expressions"
            @update:pending="pending[i] = $event"
            :label="t('searchmove.field.search_expressions')"
            :help="t('searchmove.help.expressions')"
          />
          <div class="text-caption text-medium-emphasis mt-2">
            {{ t('searchmove.templates.examples') }} <code>sibling:.nfo:exists</code>, <code>sibling:.nfo:!exists</code>,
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
              {{ t('searchmove.templates.duplicate') }}
            </v-btn>
            <v-btn
              size="small"
              variant="tonal"
              color="error"
              prepend-icon="mdi-delete"
              @click="removeTemplate(i)"
            >
              {{ t('searchmove.templates.remove') }}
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
      <v-btn variant="tonal" prepend-icon="mdi-plus" :disabled="!loaded" @click="addTemplate">
        {{ t('searchmove.templates.add') }}
      </v-btn>
    </SaveBar>
  </div>
</template>

<style scoped>
/* on a phone the counts move below a long name */
.template-name {
  flex: 1 1 180px;
  line-height: 1.4;
}
</style>
