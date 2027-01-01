<script setup lang="ts">
import { computed, nextTick, onMounted, ref, useTemplateRef, watch } from 'vue'
import { useI18n } from 'vue-i18n'
import { useIgnoredDirs } from '../composables/useIgnoredDirs'
import { useJobRunFields } from '../composables/useJobRunFields'
import { useRunStart } from '../composables/useRunStart'
import { readJson } from '../lib/api'
import type { SearchMoveRequest } from '../types'
import HelpButton from './HelpButton.vue'
import LoadState from './LoadState.vue'
import PageCard from './PageCard.vue'
import PathField from './PathField.vue'

interface Template {
  name: string
  extensions: string[]
  search_expressions: string[]
}

const { t } = useI18n()
const { modes } = useJobRunFields('searchmove')
const { starting, error, submit } = useRunStart('searchmove')

const loadConfig = async <T>(name: string) => readJson<T>(await fetch(`/api/config/${name}`))
const {
  available: ignoredDirs, selected: selectedIgnored,
  loading: ignoredLoading, error: ignoredError, load: loadIgnored,
} = useIgnoredDirs(() => loadConfig('searchmove_ignored_dirs'))

const sourceSuggestions = ref<string[]>([])
const destSuggestions = ref<string[]>([])
const templates = ref<Template[]>([])
const templatesError = ref<string | null>(null)
const selectedTemplate = ref<string | null>(null)

async function loadTemplates() {
  templatesError.value = null
  try {
    const data = await loadConfig<unknown>('searchmove_templates')
    templates.value = Array.isArray(data) ? data : []
  } catch (e) {
    templatesError.value = t('searchmove.templatesFailed', { reason: e instanceof Error ? e.message : String(e) })
  }
}
onMounted(() => {
  void loadTemplates()
  // suggestions are optional, the fields accept any text
  loadConfig<{ source_paths?: string[]; dest_paths?: string[] } | null>('searchmove_paths').then((data) => {
    sourceSuggestions.value = data?.source_paths ?? []
    destSuggestions.value = data?.dest_paths ?? []
  }).catch(() => {})
})

const mode = ref<SearchMoveRequest['mode']>('test')
const source = ref('')
const dest = ref('')
const extensions = ref(['.nfo'])
const recursive = ref(false)
const preserveDirs = ref(false)
const logname = ref('searchmove_log.txt')

// "Preserve directory structure" requires a recursive scan: unchecking
// recursive must also clear the dependent option instead of submitting a
// disabled-but-checked value.
watch(recursive, (enabled) => {
  if (!enabled) preserveDirs.value = false
})

// the expressions are edited as a list or as text, one per line
const asText = ref(false)
const text = ref('')
const list = ref<string[]>([''])
const linesOf = (value: string) => value.split('\n').map((line) => line.trim()).filter(Boolean)
const expressions = computed(() =>
  asText.value ? linesOf(text.value) : list.value.filter((entry) => entry.trim()))

function toggleText() {
  if (asText.value) list.value = expressions.value.length > 0 ? expressions.value : ['']
  else text.value = expressions.value.join('\n')
  asText.value = !asText.value
}
function removeExpression(index: number) {
  list.value.splice(index, 1)
  if (list.value.length === 0) list.value.push('')
}
function applyTemplate(name: string | null) {
  const template = templates.value.find((entry) => entry.name === name)
  if (!template) return
  extensions.value = [...template.extensions]
  list.value = template.search_expressions.length > 0 ? [...template.search_expressions] : ['']
  asText.value = false
}

const HELP = [
  ['a & b', 'searchmove.help.and'],
  ['a | b', 'searchmove.help.or'],
  ['tag:value', 'searchmove.help.value'],
  ['tag:*val*', 'searchmove.help.wildcard'],
  ['tag:exists, tag:!exists', 'searchmove.help.exists'],
  ['rating:>7, rating:4-6', 'searchmove.help.numbers'],
  ['sibling:.nfo:exists', 'searchmove.help.sibling'],
  ['fileext:.mkv', 'searchmove.help.extension'],
]

const LOOK = {
  test: { color: 'primary', icon: 'mdi-magnify' },
  copy: { color: 'primary', icon: 'mdi-content-copy' },
  move: { color: 'warning', icon: 'mdi-folder-move' },
  delete: { color: 'error', icon: 'mdi-delete' },
}
const destHint = computed(() => ({
  test: t('searchmove.destHint.test'), delete: t('searchmove.destHint.delete'), copy: undefined, move: undefined,
}[mode.value]))

// missing entries are named once a start was tried, then until they are fixed
const tried = ref(false)
const problems = computed(() => ({
  source: source.value.trim() ? undefined : t('form.sourceRequired'),
  dest: dest.value.trim() ? undefined : t('form.targetRequired'),
  expressions: expressions.value.length > 0 ? undefined : t('searchmove.expressionRequired'),
}))
const problem = (key: keyof typeof problems.value) => (tried.value ? problems.value[key] : undefined)

const formElement = useTemplateRef<HTMLElement>('formElement')
async function start() {
  tried.value = true
  if (Object.values(problems.value).some(Boolean)) {
    await nextTick()
    formElement.value?.querySelector('.v-input--error')?.scrollIntoView?.({ block: 'center' })
    return
  }
  const request: SearchMoveRequest = {
    mode: mode.value,
    source: source.value,
    dest: dest.value,
    ignored_directories: selectedIgnored.value,
    extensions: extensions.value,
    search_expressions: expressions.value,
    recursive: recursive.value,
    preserve_dirs: preserveDirs.value,
    logname: logname.value,
  }
  await submit(request, mode.value)
}
</script>

<template>
  <PageCard :title="t('searchmove.title')">
    <div ref="formElement">
      <h3 class="section">{{ t('form.directories') }}</h3>
      <v-row dense>
        <v-col cols="12" md="6">
          <PathField
            v-model="source"
            :label="t('run.source')"
            :suggestions="sourceSuggestions"
            :error="problem('source')"
            :help="t('searchmove.help.source')"
            icon="mdi-folder"
          />
        </v-col>
        <v-col cols="12" md="6">
          <PathField
            v-model="dest"
            :label="t('run.target')"
            :suggestions="destSuggestions"
            :error="problem('dest')"
            :hint="destHint"
            :help="t('searchmove.help.dest')"
            icon="mdi-folder-move"
          />
        </v-col>
        <v-col cols="12">
          <LoadState :loading="ignoredLoading" :loaded="false" :error="ignoredError" @retry="loadIgnored" />
          <v-combobox
            v-model="selectedIgnored"
            :items="ignoredDirs"
            :label="t('searchmove.field.ignored_directories')"
            :hint="t('form.ignoredHint')"
            persistent-hint
            multiple
            chips
            closable-chips
            clearable
            hide-details="auto"
            autocomplete="off"
          >
            <template #append>
              <HelpButton
                :title="t('searchmove.field.ignored_directories')"
                :help="t('searchmove.help.ignored_directories')"
              />
            </template>
          </v-combobox>
        </v-col>
      </v-row>

      <h3 class="section">{{ t('form.search') }}</h3>
      <v-row dense>
        <v-col cols="12" md="6">
          <div class="d-flex align-center ga-1">
            <v-btn-toggle v-model="mode" mandatory class="choice" density="compact" :aria-label="t('run.mode')">
              <v-btn v-for="entry in modes" :key="entry.value" :value="entry.value" class="mode">
                {{ entry.title }}
              </v-btn>
            </v-btn-toggle>
            <HelpButton :title="t('run.mode')" :help="t('searchmove.help.mode')" />
          </div>
        </v-col>
        <v-col cols="12" md="6">
          <v-text-field
            v-model="logname"
            :label="t('searchmove.field.logname')"
            :hint="t('form.logHint')"
            persistent-hint
            hide-details="auto"
          >
            <template #append>
              <HelpButton :title="t('searchmove.field.logname')" :help="t('searchmove.help.logname')" />
            </template>
          </v-text-field>
        </v-col>
        <v-col cols="12" md="6">
          <v-combobox
            v-model="extensions"
            :label="t('searchmove.field.extensions')"
            :items="['.nfo', '.mkv', '.txt', '.log']"
            multiple
            chips
            closable-chips
            hide-details
          >
            <template #append>
              <HelpButton :title="t('searchmove.field.extensions')" :help="t('searchmove.help.extensions')" />
            </template>
          </v-combobox>
        </v-col>
        <v-col cols="12" md="6">
          <v-checkbox v-model="recursive" :label="t('searchmove.field.recursive')" hide-details>
            <template #append>
              <HelpButton :title="t('searchmove.field.recursive')" :help="t('searchmove.help.recursive')" />
            </template>
          </v-checkbox>
          <v-checkbox
            v-model="preserveDirs"
            :label="t('searchmove.field.preserve_dirs')"
            :disabled="!recursive"
            hide-details
          >
            <template #append>
              <HelpButton :title="t('searchmove.field.preserve_dirs')" :help="t('searchmove.help.preserve_dirs')" />
            </template>
          </v-checkbox>
        </v-col>
      </v-row>

      <div class="d-flex flex-wrap align-center ga-3 section">
        <h3 class="heading">{{ t('searchmove.field.search_expressions') }}</h3>
        <HelpButton :title="t('searchmove.field.search_expressions')" :help="t('searchmove.help.expressions')" />
        <v-spacer />
        <v-btn
          :prepend-icon="asText ? 'mdi-format-list-bulleted' : 'mdi-code-tags'"
          size="small"
          variant="tonal"
          @click="toggleText"
        >
          {{ t(asText ? 'searchmove.asList' : 'searchmove.asText') }}
        </v-btn>
      </div>
      <LoadState :loading="false" :loaded="false" :error="templatesError" @retry="loadTemplates" />
      <v-select
        v-if="templates.length > 0"
        v-model="selectedTemplate"
        :items="templates.map((entry) => entry.name)"
        :label="t('searchmove.template')"
        hide-details
        clearable
        class="mb-3 template"
        @update:model-value="applyTemplate"
      >
        <template #append>
          <HelpButton :title="t('searchmove.template')" :help="t('searchmove.help.template')" />
        </template>
      </v-select>

      <v-textarea
        v-if="asText"
        v-model="text"
        :label="t('searchmove.perLine')"
        :error-messages="problem('expressions')"
        rows="4"
        auto-grow
        hide-details="auto"
      >
        <template #append>
          <HelpButton :title="t('searchmove.perLine')" :help="t('searchmove.help.expressions')" />
        </template>
      </v-textarea>
      <template v-else>
        <v-text-field
          v-for="(_, index) in list"
          :key="index"
          v-model="list[index]"
          :label="t('searchmove.expression', { n: index + 1 })"
          :error-messages="index === 0 ? problem('expressions') : undefined"
          hide-details="auto"
          class="mb-3"
        >
          <template #append-inner>
            <v-btn
              icon="mdi-close"
              size="x-small"
              variant="text"
              :aria-label="t('searchmove.removeExpression', { n: index + 1 })"
              @click="removeExpression(index)"
            />
          </template>
          <template v-if="index === 0" #append>
            <HelpButton :title="t('searchmove.field.search_expressions')" :help="t('searchmove.help.expressions')" />
          </template>
        </v-text-field>
        <v-btn prepend-icon="mdi-plus" size="small" variant="tonal" @click="list.push('')">
          {{ t('searchmove.addExpression') }}
        </v-btn>
      </template>

      <dl class="help text-body-2 mt-4">
        <template v-for="[code, key] in HELP" :key="key">
          <dt><code>{{ code }}</code></dt>
          <dd class="text-medium-emphasis">{{ t(key) }}</dd>
        </template>
      </dl>
    </div>

    <template #start>
      <v-alert v-if="ignoredError" type="warning" variant="tonal" class="mb-3">{{ ignoredError }}</v-alert>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <div class="d-flex justify-end">
        <v-btn
          :color="LOOK[mode].color"
          :prepend-icon="LOOK[mode].icon"
          :loading="starting"
          :disabled="ignoredLoading"
          @click="start"
        >
          {{ t(`searchmove.start.${mode}`) }}
        </v-btn>
      </div>
    </template>
  </PageCard>
</template>

<style scoped>
.section {
  margin: 32px 0 12px;
}
.section:first-child {
  margin-top: 0;
}
.heading {
  margin: 0;
}
.template {
  max-width: 420px;
}
.help {
  display: grid;
  grid-template-columns: auto 1fr;
  gap: 4px 16px;
}
/* four modes fit side by side on a phone */
@media (max-width: 600px) {
  .mode {
    padding: 0 10px;
  }
}
</style>
