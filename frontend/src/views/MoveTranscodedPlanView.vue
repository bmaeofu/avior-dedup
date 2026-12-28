<script setup lang="ts">
import { computed, ref, useTemplateRef } from 'vue'
import { useI18n } from 'vue-i18n'
import LoadState from '../components/LoadState.vue'
import PageCard from '../components/PageCard.vue'
import SaveBar from '../components/SaveBar.vue'
import { useConfirm } from '../composables/useConfirm'
import { useMoveTranscoded } from '../composables/useMoveTranscoded'
import { usePlanFile } from '../composables/usePlanFile'
import { useUnsavedChanges } from '../composables/useUnsavedChanges'
import { addLines, countMoves, selectedLines } from '../lib/planLines'

const { t } = useI18n()
const { confirm } = useConfirm()
const { loadPlanFile } = useMoveTranscoded()

const {
  text: applyText, dirty: applyDirty, loading: applyLoading, loaded: applyLoaded, error: applyError,
  saving: applySaving, saved: applySaved, load: loadApply, save: saveApply, discard: discardApply,
} = usePlanFile('to_be_moved')
const {
  text: scanText, dirty: scanDirty, loading: scanLoading, loaded: scanLoaded, error: scanError,
  saving: scanSaving, saved: scanSaved, load: loadScan, save: saveScan, discard: discardScan,
} = usePlanFile('moveplan')
const dirty = computed(() => applyDirty.value || scanDirty.value)
useUnsavedChanges(dirty)

const CATEGORIES = ['serie', 'dok', 'krimi', 'musikvideos', 'unterhaltung',
  'org_serie', 'org_dok', 'org_krimi', 'org_unterhaltung']
const categories = computed(() => CATEGORIES.map((key) => ({
  value: `moveplan_${key}`, title: `${t(`transcoded.plan.category.${key}`)} (moveplan_${key})`,
})))
const chosen = ref<string[]>([])

const noPlan = computed(() =>
  applyLoaded.value && scanLoaded.value && !applyText.value.trim() && !scanText.value.trim())
const counts = computed(() => countMoves(applyText.value))

const busy = ref(false)
const message = ref<string | null>(null)
const error = ref<string | null>(null)

async function reload() {
  if (dirty.value && !(await confirm({
    title: t('confirm.discard.title'),
    text: t('confirm.discard.textReload'),
    confirmLabel: t('confirm.discard.label'),
  }))) return
  message.value = null
  await Promise.all([loadApply(), loadScan()])
}

function isEmpty(source: string): boolean {
  if (countMoves(source).active > 0) return false
  message.value = t('transcoded.plan.empty')
  return true
}

function add(source: string) {
  if (isEmpty(source)) return
  const result = addLines(applyText.value, source)
  applyText.value = result.text
  report(result)
}

async function replace(source: string) {
  if (isEmpty(source)) return
  if (applyText.value.trim() && !(await confirm({
    title: t('transcoded.plan.replaceTitle'),
    text: t('transcoded.plan.replaceText'),
    confirmLabel: t('transcoded.plan.replaceLabel'),
  }))) return
  const result = addLines('', source)
  applyText.value = result.text
  report(result)
}

function report({ added, present }: { added: number; present: number }) {
  message.value = [
    t('transcoded.plan.added', added),
    present > 0 ? t('transcoded.plan.present', { n: present }) : '',
  ].filter(Boolean).join(', ') + '.' + (applyDirty.value ? ` ${t('transcoded.plan.notSaved')}` : '')
}

async function useCategories(action: (source: string) => void | Promise<void>) {
  busy.value = true
  message.value = null
  error.value = null
  try {
    // read all of them first, so that a failure changes nothing
    const contents = await Promise.all(chosen.value.map(loadPlanFile))
    await action(contents.join('\n'))
  } catch (e) {
    error.value = t('common.loadFailed', { reason: e instanceof Error ? e.message : String(e) })
  } finally {
    busy.value = false
  }
}

const scanEditor = useTemplateRef<{ $el: HTMLElement }>('scanEditor')
function addMarked() {
  const area = scanEditor.value?.$el.querySelector<HTMLTextAreaElement>('textarea[aria-label]')
  const lines = area ? selectedLines(scanText.value, area.selectionStart, area.selectionEnd) : ''
  if (lines) add(lines)
  else message.value = t('transcoded.plan.nothingMarked')
}
</script>

<template>
  <PageCard :title="t('nav.plan')" :subtitle="t('transcoded.plan.subtitle')" :error="error">
    <template #actions>
      <v-btn
        size="small"
        variant="tonal"
        prepend-icon="mdi-refresh"
        :loading="applyLoading || scanLoading"
        @click="reload"
      >
        {{ t('transcoded.plan.reload') }}
      </v-btn>
    </template>

    <v-alert v-if="noPlan" type="info" variant="tonal" class="mb-4">
      {{ t('transcoded.plan.none') }}
      <router-link to="/movetranscoded">{{ t('transcoded.scan.start') }}</router-link>
    </v-alert>

    <section>
      <h3>{{ t('transcoded.plan.applyTitle') }} <code>to_be_moved.txt</code></h3>
      <p class="text-body-2 text-medium-emphasis">{{ t('transcoded.plan.applyHint') }}</p>
      <LoadState :loading="applyLoading" :loaded="applyLoaded" :error="applyError" @retry="loadApply" />
      <v-textarea
        v-model="applyText"
        aria-label="to_be_moved.txt"
        rows="12"
        class="plan"
        spellcheck="false"
        hide-details
        :disabled="!applyLoaded"
      />
      <SaveBar
        :dirty="applyDirty"
        :loaded="applyLoaded"
        :saving="applySaving"
        :saved="applySaved"
        @save="saveApply"
        @discard="discardApply"
      >
        <span v-if="applyLoaded" class="text-body-2">
          {{ t('transcoded.plan.active', counts.active) }}<template v-if="counts.disabled">,
            {{ t('transcoded.plan.disabled', { n: counts.disabled }) }}</template>
        </span>
      </SaveBar>
    </section>

    <section>
      <h3>{{ t('transcoded.plan.takeTitle') }}</h3>
      <v-alert v-if="message" type="info" variant="tonal" class="mb-3" role="status">{{ message }}</v-alert>
      <v-select
        v-model="chosen"
        :items="categories"
        :label="t('transcoded.plan.categories')"
        multiple
        chips
        closable-chips
        hide-details
        class="categories mb-3"
      />
      <div class="d-flex flex-wrap ga-2">
        <v-btn
          variant="tonal"
          prepend-icon="mdi-plus"
          :loading="busy"
          :disabled="!applyLoaded || chosen.length === 0"
          @click="useCategories(add)"
        >
          {{ t('transcoded.plan.add') }}
        </v-btn>
        <v-btn
          variant="tonal"
          prepend-icon="mdi-swap-horizontal"
          :loading="busy"
          :disabled="!applyLoaded || chosen.length === 0"
          @click="useCategories(replace)"
        >
          {{ t('transcoded.plan.onlyThese') }}
        </v-btn>
      </div>
    </section>

    <section>
      <h3>{{ t('transcoded.plan.scanTitle') }} <code>moveplan.txt</code></h3>
      <p class="text-body-2 text-medium-emphasis">{{ t('transcoded.plan.scanHint') }}</p>
      <LoadState :loading="scanLoading" :loaded="scanLoaded" :error="scanError" @retry="loadScan" />
      <v-textarea
        ref="scanEditor"
        v-model="scanText"
        aria-label="moveplan.txt"
        rows="12"
        class="plan"
        spellcheck="false"
        hide-details
        :disabled="!scanLoaded"
      />
      <SaveBar
        :dirty="scanDirty"
        :loaded="scanLoaded"
        :saving="scanSaving"
        :saved="scanSaved"
        @save="saveScan"
        @discard="discardScan"
      >
        <v-btn variant="tonal" :disabled="!applyLoaded || !scanLoaded" @click="addMarked">
          {{ t('transcoded.plan.addMarked') }}
        </v-btn>
        <v-btn variant="tonal" :disabled="!applyLoaded || !scanText.trim()" @click="replace(scanText)">
          {{ t('transcoded.plan.wholePlan') }}
        </v-btn>
      </SaveBar>
    </section>
  </PageCard>
</template>

<style scoped>
section {
  margin-bottom: 32px;
}
section > p {
  margin: 4px 0 12px;
}
h3 {
  margin-bottom: 8px;
  font-size: 1rem;
  font-weight: 500;
}
.plan :deep(textarea) {
  font-family: monospace;
  font-size: 0.8rem;
}
.categories {
  max-width: 620px;
}
</style>
