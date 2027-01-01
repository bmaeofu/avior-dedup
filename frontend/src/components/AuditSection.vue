<script setup lang="ts">
import { computed, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useDisplay } from 'vuetify'
import type { ReclassifyRow } from '../types'
import HelpButton from './HelpButton.vue'

/** One group of audit rows with its selection. */
const props = defineProps<{
  title: string
  /** All rows of the section; `visible` are those the filter lets through. */
  rows: ReclassifyRow[]
  visible: ReclassifyRow[]
  selected: ReadonlySet<string>
  /** The section has something to save. */
  changed: boolean
  busy: boolean
}>()
const emit = defineEmits<{ select: [ids: string[], on: boolean]; save: [] }>()

const { t, locale } = useI18n()
const { xs } = useDisplay()

const columns = computed(() => [
  { key: 'directory' as const, title: t('transcoded.audit.column.directory') },
  { key: 'current_root' as const, title: t('transcoded.audit.column.current') },
  { key: 'proposed_target' as const, title: t('transcoded.audit.column.target') },
  { key: 'llm_genre' as const, title: t('transcoded.audit.column.genre') },
  { key: 'reason' as const, title: t('transcoded.audit.column.reason') },
  { key: 'evidence' as const, title: t('transcoded.audit.column.evidence') },
])
type Key = typeof columns.value[number]['key']
const sortKey = ref<Key>('directory')
const descending = ref(false)

const sorted = computed(() => {
  const collator = new Intl.Collator(locale.value, { sensitivity: 'base', numeric: true })
  const direction = descending.value ? -1 : 1
  return [...props.visible].sort((a, b) =>
    direction * collator.compare(a[sortKey.value].trim(), b[sortKey.value].trim()))
})
function sortBy(key: Key) {
  descending.value = sortKey.value === key && !descending.value
  sortKey.value = key
}
const ariaSort = (key: Key) =>
  (sortKey.value !== key ? 'none' : descending.value ? 'descending' : 'ascending')

const chosen = computed(() => props.rows.filter((row) => props.selected.has(row.id)).length)
const hidden = computed(() =>
  chosen.value - props.visible.filter((row) => props.selected.has(row.id)).length)
const visibleIds = () => props.visible.map((row) => row.id)
</script>

<template>
  <section class="mb-6">
    <h3>{{ title }} ({{ visible.length }})</h3>
    <div class="d-flex flex-wrap align-center ga-2 mb-2">
      <v-btn size="small" variant="tonal" :disabled="busy || !visible.length" @click="emit('select', visibleIds(), true)">
        {{ t('transcoded.audit.selectVisible', { n: visible.length }) }}
      </v-btn>
      <v-btn size="small" variant="tonal" :disabled="busy || !visible.length" @click="emit('select', visibleIds(), false)">
        {{ t('transcoded.audit.deselect') }}
      </v-btn>
      <v-btn size="small" variant="tonal" :disabled="busy || !changed" @click="emit('save')">
        {{ t('transcoded.audit.saveSection') }}
      </v-btn>
      <span class="text-body-2 text-medium-emphasis">
        {{ t('transcoded.audit.chosen', { n: chosen }) }}<template v-if="hidden">,
          {{ t('transcoded.audit.hidden', { n: hidden }) }}</template>
      </span>
    </div>

    <p v-if="!visible.length" class="text-body-2 text-medium-emphasis">
      {{ t(rows.length ? 'transcoded.audit.allHidden' : 'list.empty') }}
    </p>
    <template v-else>
      <!-- the cards on a phone have no column heads to click on -->
      <div v-if="xs" class="d-flex align-center ga-2 mb-2">
        <v-select v-model="sortKey" :items="columns" item-value="key" :label="t('transcoded.audit.sortBy')" hide-details>
          <template #append>
            <HelpButton :title="t('transcoded.audit.sortBy')" :help="t('transcoded.audit.sortByHelp')" />
          </template>
        </v-select>
        <v-btn
          :icon="descending ? 'mdi-sort-descending' : 'mdi-sort-ascending'"
          variant="tonal"
          size="small"
          :aria-label="t('transcoded.audit.turnSort')"
          @click="descending = !descending"
        />
      </div>
      <v-sheet border>
        <v-table class="audit-table" :class="{ cards: xs }">
          <thead>
            <tr>
              <th>{{ t('transcoded.audit.approve') }}</th>
              <th v-for="column in columns" :key="column.key" :aria-sort="ariaSort(column.key)">
                <button type="button" class="sort-button" @click="sortBy(column.key)">
                  {{ column.title }}
                  <v-icon v-if="sortKey === column.key" size="x-small" :icon="descending ? 'mdi-arrow-down' : 'mdi-arrow-up'" />
                </button>
              </th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in sorted" :key="row.id">
              <td>
                <v-checkbox-btn
                  :model-value="selected.has(row.id)"
                  :disabled="busy"
                  :aria-label="t('transcoded.audit.approveOne', { name: row.directory })"
                  @update:model-value="emit('select', [row.id], !!$event)"
                />
              </td>
              <td v-for="column in columns" :key="column.key" :data-label="column.title">
                <div>
                  {{ row[column.key] || '–' }}
                  <div
                    v-if="column.key === 'directory' && row.source_path && row.source_path !== row.directory"
                    class="text-body-2 text-medium-emphasis"
                  >
                    {{ row.source_path }}
                  </div>
                </div>
              </td>
            </tr>
          </tbody>
        </v-table>
      </v-sheet>
    </template>
  </section>
</template>

<style scoped>
.audit-table td {
  padding-top: 8px !important;
  padding-bottom: 8px !important;
  vertical-align: top;
}
/* only paths may break anywhere, folder names stay whole */
.audit-table td:nth-child(2) {
  overflow-wrap: anywhere;
}
.sort-button {
  width: 100%;
  font: inherit;
  text-align: inherit;
  cursor: pointer;
}
.cards thead {
  display: none;
}
.cards tr {
  display: block;
  padding: 8px 0;
  border-bottom: thin solid rgba(var(--v-border-color), var(--v-border-opacity));
}
.cards td {
  display: flex;
  gap: 12px;
  height: auto !important;
  padding: 2px 12px !important;
  border: none !important;
}
.cards td > div {
  min-width: 0;
  overflow-wrap: anywhere;
}
.cards td[data-label]::before {
  content: attr(data-label);
  flex: 0 0 90px;
  color: rgba(var(--v-theme-on-surface), var(--v-medium-emphasis-opacity));
}
</style>
