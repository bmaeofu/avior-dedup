<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useI18n } from 'vue-i18n'
import { useConfirm } from '../composables/useConfirm'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import type { MoveTranscodedPlan } from '../types'

const { loadPlan, loadPlanFile, savePlanFile } = useMoveTranscoded()
const { confirm } = useConfirm()
const { t } = useI18n()

const PLAN_GROUPS = [
  'moveplan_serie',
  'moveplan_dok',
  'moveplan_krimi',
  'moveplan_musikvideos',
  'moveplan_unterhaltung',
  'moveplan_org_krimi',
  'moveplan_org_serie',
]

const plan = ref<MoveTranscodedPlan>({ entries: [], transfer: 0, organize: 0 })
const moveplanText = ref('')
const toBeMovedText = ref('')
const selectedPlanGroups = ref<string[]>([])
const sourceEditor = ref<{ $el?: HTMLElement } | null>(null)
const error = ref<string | null>(null)
const message = ref<string | null>(null)
const loading = ref(true)
const busy = ref(false)

const transferCount = computed(() => plan.value.transfer || 0)
const organizeCount = computed(() => plan.value.organize || 0)

// snapshots of the last loaded/saved texts — unsaved edits must not be
// silently discarded by a reload
const savedMoveplan = ref('')
const savedToBeMoved = ref('')
const moveplanDirty = computed(() => moveplanText.value !== savedMoveplan.value)
const toBeMovedDirty = computed(() => toBeMovedText.value !== savedToBeMoved.value)

async function confirmDiscard(): Promise<boolean> {
  if (!moveplanDirty.value && !toBeMovedDirty.value) return true
  return confirm({
    title: t('confirm.discard.title'),
    text: t('confirm.discard.textReload'),
    confirmLabel: t('confirm.discard.label'),
  })
}

async function loadPlanTexts() {
  moveplanText.value = await loadPlanFile('moveplan')
  toBeMovedText.value = await loadPlanFile('to_be_moved')
  savedMoveplan.value = moveplanText.value
  savedToBeMoved.value = toBeMovedText.value
}

async function reloadTexts() {
  if (!(await confirmDiscard())) return
  try {
    await loadPlanTexts()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Der Plan konnte nicht geladen werden.'
  }
}

async function refresh() {
  if (!(await confirmDiscard())) return
  error.value = null
  try {
    plan.value = await loadPlan()
    await loadPlanTexts()
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Der Plan konnte nicht geladen werden.'
  } finally {
    loading.value = false
  }
}

async function persistText(name: 'moveplan' | 'to_be_moved', content: string) {
  const lines = await savePlanFile(name, content)
  message.value = `${name}.txt gespeichert (${lines} Zeilen)`
  await loadPlanTexts()
}

async function saveText(name: 'moveplan' | 'to_be_moved') {
  if (busy.value) return
  busy.value = true
  error.value = null
  try {
    const content = name === 'moveplan' ? moveplanText.value : toBeMovedText.value
    await persistText(name, content)
  } catch (e) {
    message.value = null
    error.value = e instanceof Error ? e.message : 'Die Datei konnte nicht gespeichert werden.'
  } finally {
    busy.value = false
  }
}

async function copyWholePlan() {
  if (busy.value) return
  toBeMovedText.value = moveplanText.value
  await saveText('to_be_moved')
}

async function copySelectedPlanLines() {
  if (busy.value) return
  const textarea = sourceEditor.value?.$el?.querySelector('textarea') as HTMLTextAreaElement | undefined
  if (!textarea) return
  const start = textarea.selectionStart
  const end = textarea.selectionEnd
  if (start === end) {
    message.value = 'Bitte Zeilen im moveplan markieren'
    return
  }
  const lines = moveplanText.value.split('\n')
  const startLine = moveplanText.value.slice(0, start).split('\n').length - 1
  const endLine = Math.max(startLine, moveplanText.value.slice(0, end).split('\n').length - 1)
  // the end position sits ON the last selected line — include it
  const selected = lines.slice(startLine, endLine + 1).join('\n').trimEnd()
  if (!selected) return
  toBeMovedText.value = (toBeMovedText.value.trimEnd() + '\n' + selected).trimStart()
  await saveText('to_be_moved')
  message.value = 'Markierte Zeilen wurden nach to_be_moved übernommen'
}

async function copySelectedPlanGroups() {
  if (busy.value) return
  if (!selectedPlanGroups.value.length) {
    message.value = 'Bitte mindestens eine Kategorie auswählen'
    return
  }
  busy.value = true
  try {
    for (const name of selectedPlanGroups.value) {
      const content = (await loadPlanFile(name)).trimEnd()
      if (!content) continue
      toBeMovedText.value = (toBeMovedText.value.trimEnd() + '\n' + content).trimStart()
    }
    await persistText('to_be_moved', toBeMovedText.value)
    message.value = `Übernommen: ${selectedPlanGroups.value.join(', ')}`
    selectedPlanGroups.value = []
  } catch (e) {
    error.value = e instanceof Error ? e.message : 'Die Kategorien konnten nicht übernommen werden.'
  } finally {
    busy.value = false
  }
}

onMounted(() => {
  void refresh()
})
</script>

<template>
  <v-card>
    <v-card-item>
      <v-card-title class="text-none">Planbearbeitung</v-card-title>
      <v-card-subtitle>Scan-Original und die anzuwendende Arbeitskopie.</v-card-subtitle>
    </v-card-item>
    <v-divider />

    <v-card-text>
      <v-alert v-if="error" type="error" variant="tonal" class="mb-3">{{ error }}</v-alert>
      <v-alert v-if="message" type="info" variant="tonal" class="mb-3">{{ message }}</v-alert>

      <div class="d-flex align-center flex-wrap ga-2 mb-4">
        <v-chip size="small" variant="tonal">Transfer: {{ transferCount }}</v-chip>
        <v-chip size="small" variant="tonal">Reorg: {{ organizeCount }}</v-chip>
        <v-btn size="small" variant="tonal" prepend-icon="mdi-refresh" :loading="loading" @click="refresh">
          Neu laden
        </v-btn>
      </div>

      <div class="text-subtitle-2 text-medium-emphasis mb-1">moveplan.txt (Scan-Original)</div>
      <v-textarea ref="sourceEditor" v-model="moveplanText" rows="15" density="compact" />
      <div class="d-flex flex-wrap ga-2 mb-4">
        <v-btn size="small" variant="tonal" @click="reloadTexts">Beide neu laden</v-btn>
        <v-btn size="small" variant="tonal" :loading="busy" @click="saveText('moveplan')">moveplan speichern</v-btn>
        <v-btn size="small" variant="tonal" :loading="busy" @click="copyWholePlan">Komplett nach to_be_moved</v-btn>
        <v-btn size="small" variant="tonal" :loading="busy" @click="copySelectedPlanLines">Markierte Zeilen kopieren</v-btn>
      </div>

      <v-select
        v-model="selectedPlanGroups"
        :items="PLAN_GROUPS"
        label="Kategorien auswählen"
        multiple
        chips
        density="compact"
        class="mb-2"
        style="max-width: 620px;"
      />
      <v-btn
        size="small"
        color="primary"
        variant="tonal"
        class="mb-4"
        :loading="busy"
        @click="copySelectedPlanGroups"
      >
        Kategorien übernehmen
      </v-btn>

      <div class="text-subtitle-2 text-medium-emphasis mb-1">to_be_moved.txt (Apply-Basis)</div>
      <v-textarea v-model="toBeMovedText" rows="15" density="compact" />
      <div class="d-flex flex-wrap ga-2">
        <v-btn size="small" variant="tonal" @click="reloadTexts">Beide neu laden</v-btn>
        <v-btn size="small" variant="tonal" :loading="busy" @click="saveText('to_be_moved')">to_be_moved speichern</v-btn>
      </div>
    </v-card-text>
  </v-card>
</template>
